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
