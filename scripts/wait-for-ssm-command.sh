#!/usr/bin/env bash

set -euo pipefail

document=$1
instance_id=$2
parameters=$3
wait_seconds=$4
output="${RUNNER_TEMP:?}/ssm-output"
umask 077
rm -f -- "$output"
[[ "$instance_id" =~ ^i-[0-9a-f]{17}$ ]]
[[ "$wait_seconds" =~ ^[1-9][0-9]+$ ]]

# Send once. A transport error can occur after AWS has accepted the command.
command_id=$(AWS_MAX_ATTEMPTS=1 aws ssm send-command --instance-ids "$instance_id" \
  --document-name "$document" --parameters "$parameters" --timeout-seconds 60 \
  --comment "Cred-X GitHub run ${GITHUB_RUN_ID:-manual} attempt ${GITHUB_RUN_ATTEMPT:-1}" \
  --query 'Command.CommandId' --output text)
[[ "$command_id" =~ ^[0-9a-f-]{36}$ ]]
echo "Systems Manager command: $command_id"

deadline=$((SECONDS + wait_seconds))
while (( SECONDS < deadline )); do
  if invocation=$(aws ssm get-command-invocation --command-id "$command_id" \
      --instance-id "$instance_id" --output json 2>&1); then
    status=$(jq -er .Status <<< "$invocation")
    case "$status" in
      Pending|InProgress|Delayed|Cancelling) ;;
      Success)
        # Preserve the output exactly: jq -r appends a newline even when
        # StandardOutputContent already ends in one. The fixed diagnostic
        # receipt intentionally rejects additional lines.
        jq -ej '.StandardOutputContent | strings' <<< "$invocation" > "$output"
        exit 0
        ;;
      *)
        # Preserve only in private runner scratch for the existing allowlisted
        # receipt extractor. Never upload or echo raw SSM output.
        if [[ "$document" == CredXDeployRelease ]]; then
          jq -ej '(.StandardOutputContent // "") | strings' <<< "$invocation" > "$output"
          python3 "$(dirname "$0")/ssm-deploy-failure.py" <<< "$invocation" || true
        fi
        echo "Systems Manager command $command_id ended with status $status. See the private invocation for output." >&2
        exit 1
        ;;
    esac
  elif [[ "$invocation" != *InvocationDoesNotExist* ]]; then
    echo "Unable to read Systems Manager command $command_id." >&2
    exit 1
  fi
  sleep 10
done

echo "Timed out observing Systems Manager command $command_id. Check its status before retrying." >&2
exit 1
