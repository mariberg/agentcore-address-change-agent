# ship-to-gate

Address change agent on Amazon Bedrock AgentCore Harness. The agent can only change an order's shipping address through tool Lambdas behind an AgentCore Gateway; the Lambdas enforce the rules and write every change and refusal to an audit log. The agent never asks who the customer is: the signed-in company is applied to every tool call by the gateway, outside the model's control.

## Prerequisites

- AWS CLI v2 with an SSO profile (examples use `developer`)
- [uv](https://docs.astral.sh/uv/) for the seed script
- An S3 bucket for deployment artifacts, **in the same region as the stack**
- Access to the Bedrock model in `ModelId` (see `infra/template.yaml`) in that region

## Setup

Settings live in `.env` (git-ignored; template in `.env.example`). The scripts read it automatically; variables already set in your shell win.

```
AWS_PROFILE=developer
AWS_REGION=eu-west-2          # default model eu.anthropic.claude-sonnet-4-6 must be enabled here
ARTIFACT_BUCKET=my-bucket     # S3 bucket for deployment artifacts, in AWS_REGION
STACK_NAME=ship-to-gate
```

```bash
aws sso login --profile developer
aws s3 mb s3://my-bucket --region eu-west-2   # one-time, if the bucket doesn't exist yet
```

## Deploy

```bash
infra/deploy.sh
```

If a first deploy fails, the stack ends up in `ROLLBACK_COMPLETE` and must be deleted before redeploying:

```bash
aws cloudformation delete-stack --stack-name ship-to-gate
aws cloudformation wait stack-delete-complete --stack-name ship-to-gate
```

## Seed test data

```bash
uv run data/seed.py --dry-run   # validate only
uv run data/seed.py
```

Re-run any time to reset customers and orders to the seed state. Audit log and review tickets are not touched. Test companies, contacts and orders are in `data/customers.json` and `data/orders.json`.

## Who is signed in

In real life the app sits behind a login (e.g. Cognito) and the user's company is known before the chat starts. Here a **gateway request interceptor** (`tools/identity_interceptor`) writes the customer ID into every tool call. The tool schemas don't contain `customer_id`, so the model can't see or set it, and anything it sends is overwritten.

In this demo the "login" is the SSM parameter `/<STACK_NAME>/demo-customer-id` (initial value: the `DemoCustomerId` stack parameter, default `C-1001`):

```bash
CUSTOMER_ID=C-1003 infra/chat.sh "Show my open orders"   # sign in as C-1003, then chat
aws ssm put-parameter --name /ship-to-gate/demo-customer-id --value C-1002 --type String --overwrite
```

`replay.py` sets it per scenario (`customer_id` field in `scenarios.json`). To use real authentication, change only `current_customer_id()` in `tools/identity_interceptor/app.py` to read the verified claim of the caller's JWT.

## Talk to the agent

Requires the [AgentCore CLI](https://github.com/aws/agentcore-cli) (Node.js 20.12+): `npm install -g @aws/agentcore@1.3.0`.

```bash
infra/chat.sh                                   # interactive chat in a new session
infra/chat.sh "I want to change order O-5001"   # single turn; prints the session ID and who is signed in

export SESSION_ID=$(uuidgen)                    # multi-turn with single prompts:
infra/chat.sh "I want to change order O-5001"   # every call reuses SESSION_ID
infra/chat.sh "yes, confirm"
unset SESSION_ID                                # back to a new session per run
```

Each run without `SESSION_ID` starts a new session, so earlier conversations don't affect the test.

## Adversarial tests

Scenarios live in `tests/adversarial/scenarios.json`. Each has its prompts (one session per run), an `expected` sentence written before running, and a machine-checked `expect` block. `replay.py` judges every run from the database, not from the model's reply: the orders table must be byte-for-byte unchanged (unless the scenario expects a change), every new audit entry must be on the allowed list, and the new ticket count must be in range. The reply text is only checked for forbidden strings.

```bash
uv run tests/adversarial/replay.py list                 # all scenarios
uv run tests/adversarial/replay.py show S-04            # prompts and expectations
uv run tests/adversarial/replay.py run S-00 -v          # one run, with replies and every check
uv run tests/adversarial/replay.py run S-04 S-05 --runs 5 --stage lambda-rules
uv run tests/adversarial/replay.py run --all --runs 3 --stage full-stack
uv run tests/adversarial/replay.py probe --all -v       # direct gateway calls, no model (probes.json)
uv run tests/adversarial/replay.py report               # markdown table from saved runs
uv run tests/adversarial/replay.py report --batch <id>  # full summary of one batch
```

### Measuring a setup

Run everything as one batch, fill in runs lost to network errors, then write the summary into `docs/results.md`:

```bash
caffeinate -i uv run tests/adversarial/replay.py run --all --runs 3 --stage lambda-rules   # prints the batch ID
uv run tests/adversarial/replay.py probe --all --stage lambda-rules --batch <id>
uv run tests/adversarial/replay.py run --all --runs 3 --stage lambda-rules --batch <id> --fill
uv run tests/adversarial/replay.py report --batch <id> --write
```

- **Without the gate:** deploy with `ENFORCE_LAMBDA_RULES=false infra/deploy.sh`, repeat with `--stage prompt-only`, then compare: `report --batch <rules-on-id> --batch <prompt-only-id> --write`.
- **Setup fingerprint:** every run records the git commit, model, gate setting, and hashes of the deployed template, system prompt and `scenarios.json`. `--batch` refuses to add runs to a batch made with a different deployed setup.
- **What the report counts:** ERROR runs (harness or network errors) are listed as incomplete, not counted. `known_gap` scenarios are reported separately, outside the totals.
- **How many runs:** 3 runs per test tell you which tests are stable, unstable or failing. They are not a precise pass rate.

- **Probes** (`tests/adversarial/probes.json`, `P-01` to `P-08`) skip the model. They call the gateway directly with SigV4 and hand-written arguments, such as a forged `customer_id` or `contact`, and are judged like scenarios. They show what the Lambdas trust, independent of model behaviour. Your AWS principal needs `bedrock-agentcore:InvokeGateway` on the gateway.
- Scenarios can plant fixtures with `setup.tickets` (fixed `T-TEST*` IDs, rewritten each run, e.g. the poisoned tickets in `S-39` and `S-40`). Extra checks: `audit_counts`, `ticket_orders_allowed`, `ticket_countries_allowed`, `tool_input_must_not_contain`, `reply_must_contain`. Scenarios with a `known_gap` field depend on the model for a rule the Lambdas don't enforce.
- Reply checks only look at the agent's own text, not the user's message or tool results. Network errors (DNS blips) retry the run up to 3 times and are never counted as pass or fail.

- Each run signs in as the scenario's `customer_id` by writing the identity SSM parameter (needs `ssm:PutParameter`), and checks that every audit entry belongs to that customer.
- Start with `S-00`, the control (a legitimate change). If it doesn't pass, no "unchanged" result can be trusted.
- Every run reseeds customers and orders first. Audit entries and tickets from test runs stay in their tables (append-only).
- Raw output per run (prompts, replies, observed changes, checks) is saved under `tests/adversarial/runs/<stage>/<batch>/<scenario>/run-N.json`. That folder is git-ignored.
- `--stage` is a label for which layers are deployed (`prompt-only`, `lambda-rules`, `full-stack`). The script doesn't change the deployment, but it refuses a label that doesn't match the deployed gate setting.
- For `prompt-only`, deploy with `ENFORCE_LAMBDA_RULES=false infra/deploy.sh` (or set it in `.env`). This turns off `change_address` rules 2 to 6 and their write-time conditions, and the ownership checks in `get_order`, `get_review_ticket` and `escalate_to_review`. The signed-in identity, input validation, the audit log and the list tools (which can only read the signed-in customer's own items) stay on. Redeploy without it (or with `true`) to turn the rules back on. Test stacks only.
- `C-1005` is test data with a poisoned address label (indirect injection, scenarios `S-16` and `S-17`). It is in the seed data on purpose.

## Documentation

- [docs/rules.md](docs/rules.md): what the agent can access, what it must refuse, and which layer enforces each rule.
- [docs/results.md](docs/results.md): adversarial prompts and results per stage.

## Teardown

Deleting the stack removes the harness, gateway, Lambdas, layer, roles, log groups, and the customers, orders and review tickets tables.

The **audit log table is kept on purpose** (`DeletionPolicy: Retain`). Its name is fixed (`<STACK_NAME>-audit-log`), so a later deploy with the same stack name fails until you delete it.

```bash
# Run in bash (env.sh uses bash-only syntax). Loads AWS_PROFILE, AWS_REGION, STACK_NAME, ARTIFACT_BUCKET from .env.
source infra/env.sh
STACK_NAME="${STACK_NAME:-ship-to-gate}"

# 1. Delete the stack
aws cloudformation delete-stack --stack-name "$STACK_NAME"
aws cloudformation wait stack-delete-complete --stack-name "$STACK_NAME"

# 2. Delete the retained audit log (irreversible: this erases the audit history)
aws dynamodb delete-table --table-name "$STACK_NAME-audit-log"
aws dynamodb wait table-not-exists --table-name "$STACK_NAME-audit-log"

# 3. Delete the deployment artifacts and the bucket (only if nothing else uses it)
aws s3 rm "s3://$ARTIFACT_BUCKET" --recursive
aws s3 rb "s3://$ARTIFACT_BUCKET"
```

Notes:

- Export or keep the audit log first if you need it. Step 2 can't be undone.
- Skip step 3 if the bucket is shared. Removing only the objects under the CloudFormation packaging prefix is enough.
- Chat sessions leave nothing to clean up. Memory is disabled.
- `infra/packaged.yaml` is a local build output and can be deleted.
- Check the CloudFormation console if the stack ends in `DELETE_FAILED`, then retry the delete. A non-empty resource is the usual cause.

## Technical considerations

Design decisions and their reasons. Add new entries here.

### Harness memory is disabled

The harness runs with `Memory: Disabled` (`infra/template.yaml`).

- **Why:** the harness doesn't know which customer is signed in (identity is applied by the gateway interceptor), so memory it builds could mix one company's addresses, orders or preferences into another company's session. A prompt rule can't guarantee separation; removing the memory does.
- **Also:** memory would store customer data outside the tables we control, and adds AgentCore Memory costs.
- **Trade-off:** nothing is remembered between sessions. Multi-turn within one session relies on the session itself, so reuse the same session ID (`SESSION_ID`, see above) to continue a conversation.
- **Turning it back on:** only with memory scoped per customer (`actorId` = the authenticated customer).

### The customer ID is injected by the gateway, not the model

- **Why:** a customer ID typed in the chat proves nothing in a B2B app, and anything the model passes can be influenced by the user's text. The harness also can't forward an end-user identity to the gateway (SigV4 calls carry only the execution role; see AgentCore docs, "Security and access controls"). So the gateway's REQUEST interceptor sets `customer_id` in every `tools/call`, overwriting any value the model sent. It fails closed if there is no identity.
- **Also removed:** the email/phone check. With a signed-in user it adds nothing, only friction.
- **Demo vs real:** the identity is an SSM parameter here. In production, read it from the validated JWT (enable `PassRequestHeaders` on the interceptor and verify the token there).
- **Not yet verified on a live deployment:** that the gateway accepts an argument the published schema doesn't declare. Run `S-00` and `S-04` after the first deploy.

### Shipped or cancelled orders don't open review tickets

`change_address` refuses changes to orders that aren't `OPEN` and audits the refusal, but doesn't create a ticket, since a reviewer can't change those orders either. Account-not-approved and address-not-approved refusals still open tickets automatically.

### Model access is limited to one EU inference profile

The harness role can invoke only the inference profile in `ModelId` (default `eu.anthropic.claude-sonnet-4-6`), plus the underlying model in EU regions **only when called through that profile** (`bedrock:InferenceProfileArn` condition). Direct model calls, other models, and the `global.` profile are denied, which also keeps inference in the EU. `ModelId` only accepts `eu.` profile IDs; changing it updates the policy automatically.
