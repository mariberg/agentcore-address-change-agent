#!/usr/bin/env bash
# Open a new chat session with the deployed harness (settings from .env).
# Usage: infra/chat.sh [prompt]   (with a prompt: single turn; without: interactive)
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
source "$DIR/env.sh"
STACK="${STACK_NAME:-ship-to-gate}"
REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-$(aws configure get region || true)}}"

STATUS="$(aws cloudformation describe-stacks --stack-name "$STACK" --region "$REGION" \
  --query "Stacks[0].StackStatus" --output text 2>/dev/null || echo NOT_FOUND)"
HARNESS_ID="$(aws cloudformation describe-stacks --stack-name "$STACK" --region "$REGION" \
  --query "Stacks[0].Outputs[?OutputKey=='HarnessId'].OutputValue | [0]" --output text 2>/dev/null || true)"
# AgentCore returns a misleading AccessDenied for unknown harness IDs, so fail early here.
if [ -z "$HARNESS_ID" ] || [ "$HARNESS_ID" = "None" ]; then
  echo "No harness found: stack '$STACK' in $REGION is $STATUS. Deploy it first (infra/deploy.sh)." >&2
  exit 1
fi
# Demo sign-in: the gateway's identity interceptor reads the signed-in customer from this
# SSM parameter. Set CUSTOMER_ID (shell or .env) to switch company; otherwise the current one is kept.
IDENTITY_PARAM="/$STACK/demo-customer-id"
if [ -n "${CUSTOMER_ID:-}" ]; then
  aws ssm put-parameter --region "$REGION" --name "$IDENTITY_PARAM" --type String \
    --value "$CUSTOMER_ID" --overwrite >/dev/null
fi
SIGNED_IN="$(aws ssm get-parameter --region "$REGION" --name "$IDENTITY_PARAM" \
  --query Parameter.Value --output text 2>/dev/null || echo unknown)"
SESSION="${SESSION_ID:-$(uuidgen)}"
echo "Harness $HARNESS_ID in $REGION, session $SESSION, signed in as $SIGNED_IN" >&2

if [ $# -gt 0 ]; then
  exec agentcore harness invoke --region "$REGION" --id "$HARNESS_ID" --session-id "$SESSION" --prompt "$*"
fi
exec agentcore harness invoke --region "$REGION" --id "$HARNESS_ID" --session-id "$SESSION"
