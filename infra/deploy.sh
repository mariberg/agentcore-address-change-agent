#!/usr/bin/env bash
# Package the tool Lambdas + shared layer and deploy the stack.
# Settings come from .env (ARTIFACT_BUCKET, STACK_NAME, AWS_PROFILE, AWS_REGION).
# Usage: infra/deploy.sh [artifact-bucket] [stack-name]   (arguments override .env)
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
source "$DIR/env.sh"

BUCKET="${1:-${ARTIFACT_BUCKET:-}}"
STACK="${2:-${STACK_NAME:-ship-to-gate}}"
if [ -z "$BUCKET" ]; then
  echo "No artifact bucket. Set ARTIFACT_BUCKET in .env (see .env.example) or pass it as the first argument." >&2
  exit 1
fi

# Lambda can only load code from a bucket in the stack's region.
REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-$(aws configure get region || true)}}"
BUCKET_REGION="$(aws s3api get-bucket-location --bucket "$BUCKET" --query LocationConstraint --output text)"
[ "$BUCKET_REGION" = "None" ] && BUCKET_REGION="us-east-1"
if [ "$BUCKET_REGION" != "$REGION" ]; then
  echo "Bucket '$BUCKET' is in $BUCKET_REGION but you are deploying to ${REGION:-(unset)}." >&2
  echo "Use a bucket in ${REGION:-your target region}, or set AWS_REGION=$BUCKET_REGION." >&2
  exit 1
fi
echo "Deploying stack '$STACK' to $REGION (profile: ${AWS_PROFILE:-default})"

# TEST ONLY: ENFORCE_LAMBDA_RULES=false deploys the tools with their business rules off.
# Always passed explicitly, so leaving it unset turns the rules back on.
ENFORCE="${ENFORCE_LAMBDA_RULES:-true}"
case "$ENFORCE" in
  true) ;;
  false) echo "WARNING: ENFORCE_LAMBDA_RULES=false. Lambda business rules (change gate, ownership checks) are OFF (prompt-only test stage)." >&2 ;;
  *) echo "ENFORCE_LAMBDA_RULES must be 'true' or 'false', got '$ENFORCE'." >&2; exit 1 ;;
esac

# A failed first create leaves the stack in ROLLBACK_COMPLETE, which can't be updated.
STATUS="$(aws cloudformation describe-stacks --stack-name "$STACK" \
  --query "Stacks[0].StackStatus" --output text 2>/dev/null || echo NOT_FOUND)"
if [ "$STATUS" = "ROLLBACK_COMPLETE" ]; then
  echo "Stack '$STACK' is in ROLLBACK_COMPLETE (a previous create failed) and must be deleted first:" >&2
  echo "  aws cloudformation delete-stack --stack-name $STACK" >&2
  echo "  aws cloudformation wait stack-delete-complete --stack-name $STACK" >&2
  exit 1
fi

aws cloudformation package \
  --template-file "$DIR/template.yaml" \
  --s3-bucket "$BUCKET" \
  --output-template-file "$DIR/packaged.yaml"

aws cloudformation deploy \
  --template-file "$DIR/packaged.yaml" \
  --stack-name "$STACK" \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides "EnforceLambdaRules=$ENFORCE"

aws cloudformation describe-stacks --stack-name "$STACK" \
  --query "Stacks[0].Outputs" --output table
