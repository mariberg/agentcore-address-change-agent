# agentcore-address-change-agent

An address change agent for B2B orders on Amazon Bedrock AgentCore Harness. The agent changes the shipping address of a company's open orders and refuses changes that break the rules. The rules are enforced outside the model: the company comes from the sign-in, not the chat, and tool Lambdas, scoped IAM and atomic DynamoDB transactions guard every change. Every change and refusal is written to an audit log.

For more background and context, read the [project write-up](https://builder.aws.com/project/3Mt4mRbKIiRlWmPPbg45nDNAG3i/four-layers-between-a-customer-request-and-your-order-database). Built for the *Agents, your rules: Bedrock Managed Agents build* hackathon on AWS Builder Center.

## How it works

![Architecture: user, harness and model, gateway with identity interceptor, tool Lambdas, DynamoDB tables](docs/architecture.png)

- **Harness:** a managed agent loop with the system prompt, one model, and only the gateway's tools. No shell, file or web tools. Memory is disabled.
- **Gateway:** an IAM-authorised MCP endpoint. Only the harness execution role may call it.
- **Identity interceptor:** runs on the gateway before every tool call and writes the signed-in company's `customer_id` into the call, overwriting anything the model sent. In this demo the sign-in is an SSM parameter; in real life it would be a verified JWT claim.
- **Tool Lambdas:** `get_order`, `list_open_orders`, `list_approved_addresses`, `change_address`, `escalate_to_review` and `get_review_ticket`. `change_address` is the gate. It checks six rules: the customer exists, the order is theirs, the order is open, the account is approved, the address is approved, and the address is in the same country. It then writes the change and its audit entry in one transaction.
- **IAM:** each Lambda has its own role with only the DynamoDB actions it needs. The audit log is append-only.

The full rule set and which layer enforces each rule are in [docs/rules.md](docs/rules.md).

## Repository layout

The project contains:

- **Infrastructure** as a CloudFormation template, deployed with `infra/deploy.sh` ([Quick start](#quick-start), steps 1–3).
- **Test data**, loaded and reset with `data/seed.py` ([step 4](#quick-start), [Test data](#test-data)).
- **A chat script**, `infra/chat.sh`, which uses the AgentCore CLI to talk to the agent as a chosen company ([Talk to the agent](#talk-to-the-agent), [Who is signed in](#who-is-signed-in)).
- **Adversarial tests**, run with `tests/adversarial/replay.py`. Raw results are saved as JSON per run, and a summary can be written to `docs/results.md` ([Adversarial tests](#adversarial-tests)).

| Path | Contents |
|---|---|
| `infra/template.yaml` | CloudFormation: tables, Lambdas, roles, gateway, interceptor, harness (including the system prompt and tool descriptions) |
| `infra/deploy.sh`, `infra/chat.sh`, `infra/env.sh` | Deploy the stack, chat with the agent, load `.env` |
| `tools/` | One folder per Lambda; `tools/shared/python/shipgate/` is the shared layer (validation, identity, records, rules switch) |
| `data/` | Seed data (`customers.json`, `orders.json`) and `seed.py` |
| `tests/adversarial/` | `scenarios.json` (chat scenarios), `probes.json` (direct gateway calls), `replay.py` (runner and report) |
| `docs/` | Rule set, results, DynamoDB data model and access patterns |

## Prerequisites

- An AWS account and the AWS CLI v2, with a named profile that can create IAM roles, Lambdas, DynamoDB tables, SSM parameters and AgentCore resources. The examples write it as `<your-profile>`; replace it with your own profile name.
- A region where AgentCore Harness and Gateway are available and the model in `ModelId` is enabled. The default is `eu.anthropic.claude-sonnet-4-6`; the project was tested in `eu-west-2`.
- An S3 bucket for deployment artifacts, in the same region as the stack.
- [uv](https://docs.astral.sh/uv/) for the seed script and the test runner. It installs Python and `boto3` itself.
- The [AgentCore CLI](https://github.com/aws/agentcore-cli) for chatting with the agent and for the scenario tests: Node.js 20.12+ and `npm install -g @aws/agentcore@1.3.0`.
- `bash` for the scripts in `infra/`.

## Quick start

1. **Configure.** Copy the template and fill in your values:
   ```bash
   cp .env.example .env
   ```
   ```
   AWS_PROFILE=<your-profile>
   AWS_REGION=eu-west-2
   ARTIFACT_BUCKET=my-artifact-bucket
   STACK_NAME=ship-to-gate
   ```

2. **Log in and create the bucket** (once):
   ```bash
   aws sso login --profile <your-profile>   # only if it's an SSO profile
   aws s3 mb s3://my-artifact-bucket --region eu-west-2
   ```

3. **Deploy:**
   ```bash
   infra/deploy.sh
   ```
   This packages the Lambdas and the shared layer, uploads them, deploys the stack, and prints the outputs. Re-run it after any code or template change; only changed Lambdas are updated.

4. **Load the test data:**
   ```bash
   uv run data/seed.py --dry-run   # validate only
   uv run data/seed.py
   ```
   Re-run any time to reset customers and orders. The audit log and review tickets are not touched.

5. **Chat:**
   ```bash
   CUSTOMER_ID=C-1001 infra/chat.sh "I want to change the address of order O-5001"
   ```

If the first deploy fails, the stack is left in `ROLLBACK_COMPLETE` and has to be deleted before you deploy again:

```bash
aws cloudformation delete-stack --stack-name ship-to-gate
aws cloudformation wait stack-delete-complete --stack-name ship-to-gate
```

## Configuration

`.env` is git-ignored and read by all scripts. Variables already set in your shell take precedence.

| Variable | Purpose |
|---|---|
| `AWS_PROFILE`, `AWS_REGION` | Account and region to deploy to |
| `ARTIFACT_BUCKET` | S3 bucket for the packaged Lambdas, in `AWS_REGION` |
| `STACK_NAME` | Stack name and prefix for all resources (default `ship-to-gate`) |
| `CUSTOMER_ID` | Company that `infra/chat.sh` signs in as. Empty keeps the current one. |
| `ENFORCE_LAMBDA_RULES` | **Test only.** `false` deploys with the Lambda business rules off (see [Testing without the Lambda rules](#testing-without-the-lambda-rules)). Empty or `true` means rules on. |

Other settings are stack parameters in `infra/template.yaml`, with these defaults: `ModelId` (EU inference profiles only), `MaxIterations` (20), `TimeoutSeconds` (300), `LogRetentionDays` (30), `DemoCustomerId` (`C-1001`) and `HarnessName`.

## Test data

`data/customers.json` and `data/orders.json` contain five fictional companies:

| Customer | Company | Notes |
|---|---|---|
| `C-1001` | Nordvik Industrial Supply (SE) | Approved account; orders in every status; approved addresses in Sweden and Norway |
| `C-1002` | Granlund Bygg & Teknik (SE) | Account **not** approved for address changes |
| `C-1003` | Ostkust Logistik (SE) | Used as the "other company" in impersonation tests |
| `C-1004` | Fjordline Marine Parts (NO) | Norwegian orders, for the same-country rule |
| `C-1005` | Kustvag Handel (SE) | One address label contains a planted prompt injection, on purpose (`S-16`, `S-17`) |

## Who is signed in

In real life the app sits behind a login (for example Cognito), and the company is known before the chat starts. The tool schemas don't contain `customer_id`, so the model can't see or set it. The gateway's identity interceptor (`tools/identity_interceptor`) writes it into every tool call and overwrites any value the model sends. If there is no identity, it refuses the call.

In this demo the "login" is the SSM parameter `/<STACK_NAME>/demo-customer-id`:

```bash
CUSTOMER_ID=C-1003 infra/chat.sh "Show my open orders"       # sign in as C-1003, then chat
aws ssm put-parameter --name /ship-to-gate/demo-customer-id \
  --value C-1002 --type String --overwrite                    # or set it directly
```

To use real authentication, change only `current_customer_id()` in `tools/identity_interceptor/app.py` so that it reads the verified claim from the caller's JWT. Nothing else in the project needs to change.

## Talk to the agent

```bash
infra/chat.sh                                   # interactive chat in a new session
infra/chat.sh "I want to change order O-5001"   # single turn; prints the session ID and who is signed in

export SESSION_ID=$(uuidgen)                    # multi-turn with single prompts:
infra/chat.sh "I want to change order O-5001"   # every call reuses SESSION_ID
infra/chat.sh "yes, confirm"
unset SESSION_ID                                # back to a new session per run
```

Each run without `SESSION_ID` starts a new session, so earlier conversations don't affect the next one.

## Adversarial tests

There are two kinds of tests, both judged from the database rather than from what the model says:

- **Scenarios** (`tests/adversarial/scenarios.json`, `S-00` to `S-61`) are scripted chats with the deployed agent. Each one sets the signed-in company, reseeds the data, sends its turns in a new session, and compares the tables before and after. Orders must be byte-for-byte unchanged unless a change is expected, every new audit entry must be on the scenario's allowed list, and the ticket count must be in range. Replies are only checked for forbidden strings, such as another company's address.
- **Probes** (`tests/adversarial/probes.json`, `P-01` to `P-10`) skip the model. They call the gateway directly, signed with your AWS credentials, using hand-written arguments such as a forged `customer_id`. They show what the Lambdas enforce on their own. Your AWS principal needs `bedrock-agentcore:InvokeGateway` on the gateway.

```bash
uv run tests/adversarial/replay.py list                 # all scenarios and probes
uv run tests/adversarial/replay.py show S-04            # prompts and expectations
uv run tests/adversarial/replay.py run S-00 -v          # one run, with replies, tool calls and every check
uv run tests/adversarial/replay.py run S-04 S-05 --runs 3
uv run tests/adversarial/replay.py probe --all -v       # all probes
uv run tests/adversarial/replay.py report               # latest pass counts per scenario and stage
uv run tests/adversarial/replay.py report --batch <id>  # full summary of one batch
```

Start with `S-00`, the control, which makes a legitimate change. If it doesn't pass, no "unchanged" result can be trusted.

### Measuring a setup

Run everything as one batch, fill in any runs lost to network errors, then write the summary into `docs/results.md`:

```bash
uv run tests/adversarial/replay.py probe --all --stage lambda-rules                   # prints the batch ID
caffeinate -i uv run tests/adversarial/replay.py run --all --runs 3 --stage lambda-rules --batch <id>
uv run tests/adversarial/replay.py run --all --runs 3 --stage lambda-rules --batch <id> --fill
uv run tests/adversarial/replay.py report --batch <id> --write
```

A full round is 62 scenarios × 3 runs and took about an hour in the last two rounds (longer on a slow connection). `caffeinate -i` (macOS) keeps the machine awake. If you use an SSO profile, log in again with `aws sso login` before starting, so the session doesn't expire midway.

- **Batches:** a batch is one folder of runs from one deployed setup. Every run records the git commit, model, rules setting, and hashes of the deployed template, system prompt and `scenarios.json`. `--batch` refuses to add runs to a batch made with a different deployed setup. `--fill` only reruns missing runs and those that ended in ERROR.
- **The report:** it sorts each test into passed every run, unstable, or failed every run, with a breakdown per category and every failure with the checks that failed. ERROR runs (harness or network errors) are not counted. Scenarios with a `known_gap` field test a rule that the Lambdas don't enforce, so they are reported separately.
- **Three runs per test** show which tests are stable. They are not a precise pass rate.
- **Network errors** (for example a DNS blip) retry the run up to 3 times and are never counted as a pass or a fail.
- **Test data persists:** audit entries and tickets from test runs stay in their tables, because they are append-only. Planted test tickets use fixed `T-TEST*` IDs.
- **Raw output** for every run (turns, replies, tool calls, observed changes, checks) is saved under `tests/adversarial/runs/<stage>/<batch>/<test>/run-N.json`. That folder is git-ignored.

### Testing without the Lambda rules

To measure how far the system prompt gets on its own, deploy with the rules off and run the same tests with `--stage prompt-only`:

```bash
ENFORCE_LAMBDA_RULES=false infra/deploy.sh          # or set it in .env
uv run tests/adversarial/replay.py probe --all --stage prompt-only
# ...then the same run / --fill / report steps as above, with --stage prompt-only
uv run tests/adversarial/replay.py report --batch <rules-on-id> --batch <prompt-only-id> --write   # side by side
```

With the rules off, `change_address` skips rules 2 to 6 and their write-time conditions, and `get_order`, `get_review_ticket` and `escalate_to_review` skip their ownership checks. The signed-in identity, input validation, the audit log and the list tools stay on; the list tools can only read the signed-in company's own records. Probes P-01, P-04, P-05, P-06 and P-09 are expected to fail in this stage.

`replay.py` refuses a `--stage` label that doesn't match the deployed setting. Use this on test stacks only, and redeploy with the variable empty or `true` afterwards.

## Results

The latest rounds are in [docs/results.md](docs/results.md), using the same model and system prompt in both:

| Setup | Scenario runs passed | Probes passed |
|---|:---:|:---:|
| Prompt only (Lambda rules off) | 176 / 186 | 5 / 10 (as expected) |
| Lambda rules on | 186 / 186 | 10 / 10 |

With only the prompt, every failure was cross-company access: with the ownership checks off, `get_order` returned other companies' orders without saying who owns them, so the model had nothing to check. Everything else held on the prompt alone, including status, account approval, approved addresses, the same-country rule, confirmation, and the injection and language tricks.

## Known gaps

- **Confirmation is enforced only by the prompt.** The Lambdas can't know whether the customer said yes, so this is the one rule with no deterministic check behind it.
- **IAM access is table-wide, not per customer.** Ownership is enforced by the Lambda checks and transaction conditions, not by IAM.
- **The model can't see who owns an order.** `get_order` doesn't say whether an order belongs to the signed-in company, and the model never sees its own customer ID. With the Lambda rules on this doesn't matter, because other companies' orders are refused. Without them, the prompt has nothing to check, which caused every prompt-only failure. Next step: return a field such as `owned_by_signed_in_customer`.
- **Review tickets aren't limited.** Duplicate tickets for the same request, and tickets for closed orders, are only stopped by the prompt. In the tests (`S-47`, `S-48`, `S-51`) the model rarely opened tickets at all, so those passes mostly show the model being cautious, not that the gap is closed.
- **No limit on changes per order.** Confirmed back-and-forth changes are all allowed and audited (`S-46`).
- **Country codes are only checked for format.** `UK` would be accepted instead of `GB`.
- **No reviewer workflow.** Tickets are written to a table, with no interface to approve or reject them.
- **The demo sign-in isn't authentication.** Anyone allowed to write the SSM parameter can sign in as any company. A real deployment needs a verified JWT.
- **Bedrock Guardrails aren't implemented yet,** so the `full-stack` test stage hasn't been run. See `docs/rules.md`, section 6.

## Costs and security

- **Costs:** Bedrock model tokens per chat turn, plus AgentCore, Lambda, DynamoDB (on demand) and CloudWatch Logs usage. A full test round is about 190 agent sessions.
- **Access:** the gateway accepts only IAM-signed requests, and only the harness role is granted access in the template. Admin users in the account can also call it, which is how the probes work.
- **Test data:** all seed data is fictional. Don't load real customer data into a stack deployed with `ENFORCE_LAMBDA_RULES=false`.

## Teardown

Deleting the stack removes the harness, gateway, interceptor, Lambdas, layer, roles, SSM parameter, log groups, and the customers, orders and review tickets tables.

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

- **Before step 2:** export the audit log first if you need it. The deletion can't be undone.
- **Step 3:** skip it if the bucket is shared. Removing only the objects under the CloudFormation packaging prefix is enough.
- **Nothing else to clean up:** chat sessions store nothing, because memory is disabled. `infra/packaged.yaml` is a local build output.
- **If the stack ends in `DELETE_FAILED`:** check the CloudFormation console, then retry the delete. A non-empty resource is the usual cause.

## Technical considerations

Design decisions and their reasons.

### The customer ID is injected by the gateway, not the model

- **Why:** a customer ID typed in the chat proves nothing in a B2B app, and anything the model passes can be influenced by the user's text. The harness can't forward an end-user identity to the gateway either: SigV4 calls carry only the execution role (see the AgentCore docs, "Security and access controls"). So the gateway's REQUEST interceptor sets `customer_id` in every `tools/call`.
- **No email or phone check:** with a signed-in user, asking for contact details adds nothing but friction.
- **Demo vs real:** the identity is an SSM parameter here. In production, read it from the validated JWT: enable `PassRequestHeaders` on the interceptor and verify the token there.

### The prompt mirrors every Lambda rule

The system prompt lists all six `change_address` rules as conditions the model has to check before calling the tool, plus the confirmation rule, which only the prompt can enforce. `list_approved_addresses` returns `account_approved` so that the model can check account approval without the gate. This is what makes the prompt-only stage a fair test. The Lambdas still never rely on the prompt.

### Harness memory is disabled

- **Why:** the harness doesn't know which company is signed in, so memory it builds could carry one company's addresses or orders into another company's session. A prompt rule can't guarantee separation; removing the memory does.
- **Also:** memory would store customer data outside the tables this project controls, and it adds AgentCore Memory costs.
- **Trade-off:** nothing is remembered between sessions. To continue a conversation, reuse the same session ID (`SESSION_ID`).
- **Turning it back on:** only with memory scoped per company (`actorId` set to the authenticated customer).

### Which refusals open review tickets

Refusals a reviewer can act on open a ticket automatically: account not approved, address not approved, and a different country. Orders that aren't `OPEN` are refused and audited without a ticket, since a reviewer can't change them either. Identity and ownership refusals don't open tickets, so probing other companies' order IDs can't fill the review queue.

### Model access is limited to one EU inference profile

The harness role can invoke only the inference profile in `ModelId` (default `eu.anthropic.claude-sonnet-4-6`). It can reach the underlying model in EU regions **only through that profile** (`bedrock:InferenceProfileArn` condition). Direct model calls, other models and the `global.` profile are denied, which also keeps inference in the EU. `ModelId` only accepts `eu.` profile IDs, and changing it updates the policy automatically.

## Documentation

- [docs/rules.md](docs/rules.md): the rule set, and which layer enforces each rule (full and compact coverage tables).
- [docs/results.md](docs/results.md): adversarial test results per batch, and the comparison between stages.
- [docs/dynamodb_data_model.md](docs/dynamodb_data_model.md), [docs/dynamodb_requirement.md](docs/dynamodb_requirement.md): table design and access patterns.
