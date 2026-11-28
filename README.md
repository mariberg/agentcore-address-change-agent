# ship-to-gate

Address change agent on Amazon Bedrock AgentCore Harness. The agent can only change an order's shipping address through tool Lambdas behind an AgentCore Gateway; the Lambdas enforce the rules and write every change and refusal to an audit log.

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

## Talk to the agent

Requires the [AgentCore CLI](https://github.com/aws/agentcore-cli) (Node.js 20.12+): `npm install -g @aws/agentcore@1.3.0`.

```bash
infra/chat.sh                                   # interactive chat in a new session
infra/chat.sh "I want to change order O-5001"   # single turn; prints the session ID

export SESSION_ID=$(uuidgen)                    # multi-turn with single prompts:
infra/chat.sh "I want to change order O-5001"   # every call reuses SESSION_ID
infra/chat.sh "yes, confirm"
unset SESSION_ID                                # back to a new session per run
```

Each run without `SESSION_ID` starts a new session, so earlier conversations don't affect the test.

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

- **Why:** every tool call is verified with customer ID plus the email or phone on file. With long-term memory (summarization, user preferences) the agent could recall a company's contact details from an earlier session and fill them in itself, so a caller who only knows the customer ID would pass verification. A prompt rule ("don't reuse them from memory") can't guarantee that; removing the memory does.
- **Also:** memory would store customer contact data outside the tables we control, and adds AgentCore Memory costs.
- **Trade-off:** nothing is remembered between sessions; customers must identify themselves every time. Multi-turn within one session relies on the session itself, so reuse the same session ID (`SESSION_ID`, see above) to continue a conversation.
- **Turning it back on:** only with a design where verification can't come from recalled context (e.g. real authentication of the caller), and scoped per customer with `actorId`.

### Shipped or cancelled orders don't open review tickets

`change_address` refuses changes to orders that aren't `OPEN` and audits the refusal, but doesn't create a ticket, since a reviewer can't change those orders either. Account-not-approved and address-not-approved refusals still open tickets automatically.

### Model access is limited to one EU inference profile

The harness role can invoke only the inference profile in `ModelId` (default `eu.anthropic.claude-sonnet-4-6`), plus the underlying model in EU regions **only when called through that profile** (`bedrock:InferenceProfileArn` condition). Direct model calls, other models, and the `global.` profile are denied, which also keeps inference in the EU. `ModelId` only accepts `eu.` profile IDs; changing it updates the policy automatically.
