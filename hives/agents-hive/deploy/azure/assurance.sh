#!/usr/bin/env bash
# Read and answer what Patricia's weekly trust evaluation recorded in Azure, and check her
# audit log, and hosted Barry's when he is deployed, against its immutable copy.
#
# The weekly job (eval/weekly.sh) keeps its results, its review queue and its audit log on
# the deployment's file share, under assurance/. Drift it found holds promotion: deploy.sh
# reads the queue before it deploys. This downloads assurance/ to a temporary directory
# and runs workflows-hive's review_queue.py on it, so an answer is given the way a local
# one is: by a person, at an interactive terminal, under their actor id (--by, or
# WORKFLOWS_HIVE_ACTOR), recorded in the audit log with via "cli". An answer counts only
# while the audit log backs it and its item is as it was written; when one no longer does,
# ask-again puts what an evaluation found back in the queue, from its results entry, with
# agents-hive's trust_eval.py. The item and the audit log then go back to the share, unless
# the share's log changed meanwhile (the job ran, say), in which case nothing is uploaded
# and you answer or ask again. The
# job pushes the new audit entries to the immutable copy when it next runs. Barry's server
# pushes his own log to his copy after each run settles; check compares it with the log on
# his share.
#
# Usage:
#   ./assurance.sh list    <resource-group> [--all]
#   ./assurance.sh show    <resource-group> ID
#   ./assurance.sh approve <resource-group> ID [--by ACTOR-ID] [--key FILE [--ssh-keygen PATH]]
#   ./assurance.sh deny    <resource-group> ID --reason TEXT [--by ACTOR-ID] [--key FILE [--ssh-keygen PATH]]
#   ./assurance.sh ask-again <resource-group> RESULT-ID [--finding not-run]
#   ./assurance.sh check   <resource-group>    # each audit log against its immutable copy
# Needs: az login, as someone who can read the data account's key; check also needs
# Storage Blob Data Reader on the audit container (main.bicep's auditReaders).
set -euo pipefail

usage() {
  sed -n 's/^#   \(\.\/assurance\.sh .*\)/  \1/p' "$0" >&2
  exit 2
}
[ "$#" -ge 2 ] || usage
command=$1 rg=$2
shift 2
case "$command" in list|show|approve|deny|ask-again|check) ;; *) usage ;; esac

here=$(cd "$(dirname "$0")" && pwd)
root=$(git -C "$here" rev-parse --show-toplevel)
queue_py=$root/hives/workflows-hive/scripts/review_queue.py
eval_py=$root/hives/agents-hive/scripts/trust_eval.py
share=hive-a2a-data

outputs=$(az deployment group show --resource-group "$rg" --name main --query properties.outputs -o json) || {
  echo "error: couldn't read the deployment in $rg" >&2
  exit 1
}
value() { python3 -c 'import json, sys; print((json.loads(sys.argv[1]).get(sys.argv[2]) or {}).get("value", ""))' "$outputs" "$1"; }
account=$(value dataAccount) blob=$(value auditBlobUrl) barry_blob=$(value barryAuditBlobUrl)
if [ -z "$account" ]; then
  echo "error: the template deployed in $rg predates the weekly evaluation; there is nothing to read" >&2
  exit 1
fi
# The share takes the account key; it goes in the environment, never an argument.
AZURE_STORAGE_KEY=$(az storage account keys list --resource-group "$rg" --account-name "$account" \
  --query '[0].value' -o tsv)
export AZURE_STORAGE_KEY

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
state=$work/assurance
queue() { python3 "$queue_py" --state-dir "$state/runs" --queue-dir "$state/queue" --audit "$state/audit.jsonl" "$@"; }
ask_again() { python3 "$eval_py" ask-again --state-dir "$state/runs" --queue-dir "$state/queue" \
  --audit "$state/audit.jsonl" --results "$state/results.jsonl" "$@"; }

# The share's audit log's etag, or "none" before the job has written one. Only Azure saying
# the log isn't there reads as none: a lookup that fails any other way fails here, since
# failing the same way before and after an answer would hide a log that changed between.
etag() {
  local found
  if found=$(az storage file show --account-name "$account" --share-name "$share" --path assurance/audit.jsonl \
      --query properties.etag -o tsv 2> "$work/etag.err") && [ -n "$found" ]; then
    echo "$found"
  elif grep -qE 'ResourceNotFound|ParentNotFound' "$work/etag.err"; then
    echo none
  else
    echo "error: couldn't tell which version of the audit log the share has, so nothing was uploaded:" >&2
    cat "$work/etag.err" >&2
    return 1
  fi
}

# An answer's etag is read before the download, so a log the job wrote at any point after
# it, during the download included, stops the upload rather than being overwritten.
case "$command" in approve|deny|ask-again) before=$(etag) ;; esac
az storage file download-batch --account-name "$account" --source "$share" --pattern 'assurance/*' \
  --destination "$work" -o none
mkdir -p "$state/queue" "$state/runs"
if [ -f "$state/audit.jsonl" ]; then cp "$state/audit.jsonl" "$work/audit.before"; else : > "$work/audit.before"; fi

# Whether this command's only change was to log an answer it refused.
refusal_logged() {
  [ -f "$state/audit.jsonl" ] && ! cmp -s "$state/audit.jsonl" "$work/audit.before" &&
    tail -n 1 "$state/audit.jsonl" |
    python3 -c 'import json, sys; sys.exit(json.loads(sys.stdin.read())["kind"] != "answer.refused")' 2>/dev/null
}

case "$command" in
  list|show)
    queue "$command" "$@" ;;
  approve|deny|ask-again)
    status=0
    if [ "$command" = ask-again ]; then ask_again "$@" || status=$?; else queue "$command" "$@" || status=$?; fi
    # An answer from someone who may not give it changes only the log, which still goes back.
    if [ "$status" -ne 0 ] && ! refusal_logged; then exit "$status"; fi
    after=$(etag)
    if [ "$after" != "$before" ]; then
      echo "error: the share's audit log changed while you answered (the weekly job may be running);" \
        "nothing was uploaded, so answer again once it is done" >&2
      exit 1
    fi
    # The audit entry first: an answer the log records but the queue doesn't show is safer
    # than the other way round. If the second upload fails after ask-again, the finding still
    # holds, and it can be asked about again.
    az storage file upload --account-name "$account" --share-name "$share" \
      --source "$state/audit.jsonl" --path assurance/audit.jsonl -o none
    if [ "$status" -ne 0 ]; then
      echo "the refusal is in the share's audit log; the item is still open" >&2
      exit "$status"
    fi
    az storage file upload-batch --account-name "$account" --destination "$share" \
      --destination-path assurance/queue --source "$state/queue" -o none
    did=answered
    [ "$command" != ask-again ] || did=asked
    echo "$did on the share; the weekly job pushes the audit entry to its immutable copy when it next runs" ;;
  check)
    status=0
    python3 "$here/audit_blob.py" check "$state/audit.jsonl" "$blob" || status=1
    if [ -n "$barry_blob" ]; then
      # Barry's log is on his own share, at its top; before his first run there is none, and
      # only that is checked as an empty log. Any other failure (sign-in, permissions, a
      # missing share) is reported as itself, not as a log that doesn't match its copy.
      if az storage file download --account-name "$account" --share-name hive-barry-data --path audit.jsonl \
          --dest "$work/barry-audit.jsonl" -o none 2> "$work/barry-download.err"; then
        python3 "$here/audit_blob.py" check "$work/barry-audit.jsonl" "$barry_blob" || status=1
      elif grep -q ResourceNotFound "$work/barry-download.err"; then
        : > "$work/barry-audit.jsonl"
        python3 "$here/audit_blob.py" check "$work/barry-audit.jsonl" "$barry_blob" || status=1
      else
        echo "error: couldn't download Barry's log, audit.jsonl on the hive-barry-data share, so it" \
          "wasn't checked:" >&2
        cat "$work/barry-download.err" >&2
        status=1
      fi
    fi
    exit "$status" ;;
esac
