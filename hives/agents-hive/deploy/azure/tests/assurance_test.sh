#!/usr/bin/env bash
# Exercise assurance.sh against a stubbed az whose file share is a local directory. The
# hosted queue lists what the weekly evaluation found; an answer at a terminal goes back
# to the share with its audit entry, the key only ever in the environment; an answer
# without a terminal is refused and nothing is uploaded; ask-again puts a finding whose item
# was lost back in the queue, and can be run again when an upload fails; and when the share's audit log
# changes while a person answers, or just after the download, before the answer began,
# or the log's version can't be read, nothing is uploaded. check compares each audit log
# with its copy, Barry's too when he is deployed; a missing log on his share is checked as
# empty, and any other failed download is reported as itself. A template from before the
# weekly job has nothing to read. Bash 3.2 safe; run it with /bin/bash on macOS.
#
# Usage: tests/assurance_test.sh        (from hives/agents-hive/deploy/azure, or anywhere)
set -u

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../../../../.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fail=0
export STUB="$work/stub"

# The stub. $STUB/share is the file share; $STUB/outputs the last deployment's outputs.
# Every call is appended to $STUB/calls. Once $STUB/race exists, the share's audit log
# gains a line the first time its etag is read after that; once $STUB/race-download
# exists, it gains one just after the download.
mkdir -p "$work/bin"
cat > "$work/bin/az" <<'STUB'
#!/usr/bin/env bash
args="$*"
echo "$args" >> "$STUB/calls"
echo "${AZURE_STORAGE_KEY:-}" >> "$STUB/keys"
arg() { printf '%s' "$args" | sed -n "s/.*$1 \([^ ]*\).*/\1/p"; }
case "$args" in
  "deployment group show"*) cat "$STUB/outputs" ;;
  "storage account keys list"*) echo "s3cretkey" ;;
  "storage file download-batch"*)
    mkdir -p "$(arg --destination)" && cp -R "$STUB/share/assurance" "$(arg --destination)/"
    [ ! -f "$STUB/read-only-queue" ] || chmod 555 "$(arg --destination)/assurance/queue"
    [ ! -f "$STUB/race-download" ] || echo '{"seq": 98}' >> "$STUB/share/assurance/audit.jsonl" ;;
  "storage file download "*)
    # Barry's share: $STUB/barry-download-error, when it exists, is what a failed download
    # prints; without a log there, az's "not found".
    if [ -f "$STUB/barry-download-error" ]; then
      cat "$STUB/barry-download-error" >&2; exit 1
    elif [ ! -f "$STUB/share/hive-barry-data/$(arg --path)" ]; then
      printf 'The specified resource does not exist.\nErrorCode:ResourceNotFound\n' >&2; exit 1
    fi
    cp "$STUB/share/hive-barry-data/$(arg --path)" "$(arg --dest)" ;;
  "storage file show"*)
    log="$STUB/share/assurance/audit.jsonl"
    # Once $STUB/etag-error exists, every lookup fails with it; $STUB/etag-error-later spares the first.
    if [ -f "$STUB/etag-error" ]; then cat "$STUB/etag-error" >&2; exit 1; fi
    if [ -f "$STUB/etag-empty" ]; then exit 0; fi
    if [ -f "$STUB/etag-error-later" ]; then mv "$STUB/etag-error-later" "$STUB/etag-error"; fi
    if [ ! -f "$log" ]; then
      printf 'The specified resource does not exist.\nErrorCode:%s\n' "${NOT_FOUND:-ResourceNotFound}" >&2; exit 3
    fi
    if [ -f "$STUB/race" ] && [ ! -f "$STUB/raced" ]; then
      touch "$STUB/raced"
    elif [ -f "$STUB/raced" ] && [ ! -f "$STUB/raced2" ]; then
      touch "$STUB/raced2"; echo '{"seq": 99}' >> "$log"
    fi
    cksum < "$log" | cut -d' ' -f1 ;;
  "storage file upload-batch"*)
    if [ -f "$STUB/fail-queue-upload" ]; then echo "the network dropped" >&2; exit 1; fi
    cp -R "$(arg --source)/." "$STUB/share/$(arg --destination-path)/" ;;
  "storage file upload"*)
    cp "$(arg --source)" "$STUB/share/$(arg --path)" ;;
esac
STUB
chmod +x "$work/bin/az"

# A share as the weekly job leaves it after it found drift: one open item and its audit
# entries.
setup() {
  rm -rf "$STUB" && mkdir -p "$STUB/share/assurance"
  : > "$STUB/calls"
  echo '{"dataAccount": {"value": "patriciasttest"}, "auditBlobUrl": {"value": "https://patricialogtest.blob.core.windows.net/audit/patricia.jsonl"}}' \
    > "$STUB/outputs"
  item=$(python3 - "$repo" "$STUB/share/assurance" <<'PY'
import importlib.util, json, sys
from pathlib import Path
repo, state = Path(sys.argv[1]), Path(sys.argv[2])
spec = importlib.util.spec_from_file_location("engine", repo / "hives/workflows-hive/scripts/run.py")
engine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(engine)
e = engine.Engine(state / "runs", queue=state / "queue", audit=state / "audit.jsonl", log=lambda *a: None)
passport = json.loads((repo / "hives/agents-hive/passports/patricia/passport.json").read_text())
agent = {"passport": "patricia", "version": 10, "sha256": "a" * 64}
e.append_audit({"kind": "eval.ran", "agent": agent, "result": "2030-11-02-patricia-weekly-eval"})
(state / "results.jsonl").write_text(json.dumps({
    "id": "2030-11-02-patricia-weekly-eval", "at": "2030-11-02T05:00:00Z", "kind": "eval", "summary": "met 15 of 17",
    "eval": {"passport": "patricia", "pins": "sha256:x", "findings": ["drift"], "runs": [{"met": 15, "of": 17}] * 2}}) + "\n")
print(e.drift(agent, "2030-11-02-patricia-weekly-eval", {"summary": "met 15 of 17", "approval": passport["eval"]["approval"]},
              "drift")["id"])
PY
)
}
approver=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["eval"]["approval"]["approvers"][0])' \
  "$repo/hives/agents-hive/passports/patricia/passport.json")
# assurance ARGS... — run it with no terminal; in_terminal ARGS... — with one.
assurance() { out=$(PATH="$work/bin:$PATH" /bin/bash "$here/../assurance.sh" "$@" 2>&1 </dev/null); code=$?; }
# A pseudo-terminal for the command's stdin and stdout, as a person's would be; its output
# is copied out until it exits.
cat > "$work/tty.py" <<'PY'
import os, subprocess, sys
leader, follower = os.openpty()
child = subprocess.Popen(sys.argv[1:], stdin=follower, stdout=follower, stderr=follower)
os.close(follower)
while True:
    try:
        data = os.read(leader, 4096)
    except OSError:
        break
    if not data:
        break
    sys.stdout.buffer.write(data)
sys.exit(child.wait())
PY
in_terminal() {
  out=$(PATH="$work/bin:$PATH" WORKFLOWS_HIVE_ACTOR="$approver" python3 "$work/tty.py" \
    /bin/bash "$here/../assurance.sh" "$@" 2>&1 </dev/null)
  code=$?
}
check() {  # LABEL CONDITION...
  local label="$1"; shift
  if "$@"; then echo "pass  $label"; else echo "FAIL  $label"; printf '%s\n' "$out" | sed 's/^/      /'; fail=1; fi
}
has() { printf '%s\n' "$out" | grep -q -- "$1"; }
status() { python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["status"])' \
  "$STUB/share/assurance/queue/${item#sha256:}.json"; }

setup
assurance list rg-test
check "list: shows the drift the weekly evaluation found" \
  eval '[ "$code" -eq 0 ] && has "${item:7:12}" && has drift'

setup
in_terminal approve rg-test "$item"
check "approve at a terminal: the item and its audit entry go back to the share" \
  eval '[ "$code" -eq 0 ] && [ "$(status)" = answered ] \
   && grep -q "\"kind\": \"drift.answered\"" "$STUB/share/assurance/audit.jsonl" \
   && python3 "$repo/hives/knowledge-hive/scripts/check_audit.py" "$STUB/share/assurance/audit.jsonl" >/dev/null \
   && has "pushes the audit entry to its immutable copy when it next runs"'
check "approve: the account key is only ever in the environment" \
  eval 'grep -q s3cretkey "$STUB/keys" && ! grep -q s3cretkey "$STUB/calls"'

setup
assurance approve rg-test "$item" --by usr_test
check "approve without a terminal: refused, and nothing is uploaded" \
  eval '[ "$code" -ne 0 ] && has "refusing to answer without an interactive terminal" \
   && [ "$(status)" = open ] && ! grep -q "^storage file upload" "$STUB/calls"'

setup
in_terminal approve rg-test "$item" --by usr_other
check "approve by someone the passport doesn't name: refused, and only the refusal goes to the share" \
  eval '[ "$code" -ne 0 ] && has "isn.t one of those who may answer" && has "the refusal is in the share.s audit log" \
   && ! has "answered on the share" && [ "$(status)" = open ] \
   && tail -n 1 "$STUB/share/assurance/audit.jsonl" | grep -q "\"kind\": \"answer.refused\"" \
   && ! grep -q "^storage file upload-batch" "$STUB/calls"'
: > "$STUB/calls"
assurance approve rg-test "$item"
check "a later failure uploads nothing, though the log it downloaded ends with a refusal" \
  eval '[ "$code" -ne 0 ] && ! has "the refusal is in" && ! grep -q "^storage file upload" "$STUB/calls"'
in_terminal approve rg-test "$item"
check "then the named approver's answer is taken" eval '[ "$code" -eq 0 ] && [ "$(status)" = answered ]'
in_terminal approve rg-test "$item"
check "a second answer fails" eval '[ "$code" -ne 0 ] && has "only an open item can be answered"'

setup
touch "$STUB/read-only-queue"
TMPDIR="$work/readonly" && mkdir -p "$TMPDIR" && export TMPDIR
in_terminal approve rg-test "$item"
chmod -R u+w "$TMPDIR" && unset TMPDIR
check "an answer whose item can't be written after its log entry: nothing is uploaded" \
  eval '[ "$code" -ne 0 ] && ! has "the refusal is in" && [ "$(status)" = open ] \
   && ! grep -q "^storage file upload" "$STUB/calls"'

setup
touch "$STUB/race"
in_terminal approve rg-test "$item" --by usr_other
check "a refusal while the job writes the log: nothing is uploaded" \
  eval '[ "$code" -ne 0 ] && has "audit log changed while you answered" && ! grep -q "^storage file upload" "$STUB/calls"'

# promoted: the promotion check on the share as deploy.sh runs it, its refusal in $out.
promoted() {
  out=$(python3 "$repo/hives/agents-hive/scripts/trust_eval.py" promotion patricia --state-dir "$work/none/runs" \
    --queue-dir "$STUB/share/assurance/queue" --audit "$STUB/share/assurance/audit.jsonl" \
    --results "$STUB/share/assurance/results.jsonl" 2>&1)
}
setup
rm "$STUB/share/assurance/queue/${item#sha256:}.json"
check "a lost item: promotion still holds, and says how to ask again" \
  eval '! promoted && has "is missing from the queue" && has "ask-again 2030-11-02-patricia-weekly-eval"'
assurance ask-again rg-test 2030-11-02-patricia-weekly-eval
check "ask-again: a new item and its audit entry go to the share, with no terminal needed" \
  eval '[ "$code" -eq 0 ] && has "asked: sha256:" && has "asked on the share" \
   && [ "$(ls "$STUB/share/assurance/queue" | grep -c json)" -eq 1 ] && ! promoted && has "until a person answers it"'
item=$(printf '%s\n' "$out" | sed -n 's/.*drift \(sha256:[0-9a-f]*\) holds.*/\1/p')
in_terminal approve rg-test "$item"
check "ask-again, then approve: promotion goes on" eval '[ "$code" -eq 0 ] && promoted'

setup
rm "$STUB/share/assurance/queue/${item#sha256:}.json"
touch "$STUB/fail-queue-upload"
assurance ask-again rg-test 2030-11-02-patricia-weekly-eval
check "ask-again when the item's upload fails after the log's: it fails, and promotion holds" \
  eval '[ "$code" -ne 0 ] && ! promoted && has "is missing from the queue"'
rm "$STUB/fail-queue-upload"
assurance ask-again rg-test 2030-11-02-patricia-weekly-eval
check "ask-again once more: it is asked" \
  eval '[ "$code" -eq 0 ] && ! promoted && has "until a person answers it"'

setup
assurance ask-again rg-test 2030-11-02-nobody-weekly-eval
check "ask-again about no evaluation: refused, and nothing is uploaded" \
  eval '[ "$code" -ne 0 ] && has "refused: no evaluation" && ! grep -q "^storage file upload" "$STUB/calls"'

setup
touch "$STUB/race"
in_terminal deny rg-test "$item" --reason "the provider changed the model"
check "deny while the job writes the log: nothing is uploaded" \
  eval '[ "$code" -ne 0 ] && has "the share.s audit log changed while you answered" \
   && [ "$(status)" = open ] && ! grep -q "^storage file upload" "$STUB/calls"'

setup
touch "$STUB/race-download"
in_terminal approve rg-test "$item"
check "approve when the job wrote the log just after the download: nothing is uploaded" \
  eval '[ "$code" -ne 0 ] && has "the share.s audit log changed while you answered" \
   && [ "$(status)" = open ] && grep -q "\"seq\": 98" "$STUB/share/assurance/audit.jsonl" \
   && ! grep -q "^storage file upload" "$STUB/calls"'

# A lookup of the log's version that fails isn't "no log yet": taken as that both times, it
# would hide a log the job wrote between them.
setup
echo "ErrorCode:AuthorizationFailure" > "$STUB/etag-error"
touch "$STUB/race-download"
in_terminal approve rg-test "$item"
check "approve when the log's version can't be read: stopped before the download, and nothing is uploaded" \
  eval '[ "$code" -ne 0 ] && has "couldn.t tell which version of the audit log" && has "ErrorCode:AuthorizationFailure" \
   && [ "$(status)" = open ] && ! grep -qE "^storage file (upload|download)" "$STUB/calls"'

for by in "$approver" usr_other; do
  setup
  echo "ErrorCode:AuthorizationFailure" > "$STUB/etag-error-later"
  in_terminal approve rg-test "$item" --by "$by"
  check "approve by $by when only the second lookup fails: nothing is uploaded" \
    eval '[ "$code" -ne 0 ] && has "couldn.t tell which version of the audit log" && [ "$(status)" = open ] \
     && ! grep -q "^storage file upload" "$STUB/calls"'
done

setup
touch "$STUB/etag-empty"
in_terminal approve rg-test "$item"
check "approve when the lookup succeeds but gives no version: nothing is uploaded" \
  eval '[ "$code" -ne 0 ] && has "couldn.t tell which version of the audit log" && [ "$(status)" = open ] \
   && ! grep -q "^storage file upload" "$STUB/calls"'

for NOT_FOUND in ResourceNotFound ParentNotFound; do
  export NOT_FOUND
  setup
  rm "$STUB/share/assurance/audit.jsonl" "$STUB/share/assurance/queue/${item#sha256:}.json"
  assurance ask-again rg-test 2030-11-02-patricia-weekly-eval
  check "ask-again when the share has no log yet ($NOT_FOUND): asked, and the new log is uploaded" \
    eval '[ "$code" -eq 0 ] && has "asked on the share" && [ -f "$STUB/share/assurance/audit.jsonl" ]'
done
unset NOT_FOUND

# check runs audit_blob.py on each log and its copy. URLs it refuses before any request keep
# this offline; what's checked is which logs go to which copies.
setup
echo '{"dataAccount": {"value": "patriciasttest"}, "auditBlobUrl": {"value": "http://patricia-copy"}}' > "$STUB/outputs"
assurance check rg-test
check "check without Barry: only Patricia's log, against her copy" \
  eval '[ "$code" -ne 0 ] && has "http://patricia-copy isn.t an https URL" && ! has barry-copy \
   && ! grep -q "share-name hive-barry-data" "$STUB/calls"'

setup
echo '{"dataAccount": {"value": "patriciasttest"}, "auditBlobUrl": {"value": "http://patricia-copy"},
  "barryAuditBlobUrl": {"value": "http://barry-copy"}}' > "$STUB/outputs"
mkdir -p "$STUB/share/hive-barry-data" && echo '{"seq": 1}' > "$STUB/share/hive-barry-data/audit.jsonl"
assurance check rg-test
check "check with Barry: his log, from his share, against his copy too" \
  eval '[ "$code" -ne 0 ] && has "http://patricia-copy isn.t an https URL" && has "http://barry-copy isn.t an https URL" \
   && grep -q "^storage file download --account-name patriciasttest --share-name hive-barry-data --path audit.jsonl" "$STUB/calls"'

# Before Barry's first run his share has no log: that, and only that, is checked as an
# empty one. Any other failed download is reported as itself, and his copy isn't read.
setup
echo '{"dataAccount": {"value": "patriciasttest"}, "auditBlobUrl": {"value": "http://patricia-copy"},
  "barryAuditBlobUrl": {"value": "http://barry-copy"}}' > "$STUB/outputs"
assurance check rg-test
check "check with Barry and no log on his share yet: checked as an empty log" \
  eval '[ "$code" -ne 0 ] && has "http://barry-copy isn.t an https URL" && ! has "couldn.t download"'

setup
echo '{"dataAccount": {"value": "patriciasttest"}, "auditBlobUrl": {"value": "http://patricia-copy"},
  "barryAuditBlobUrl": {"value": "http://barry-copy"}}' > "$STUB/outputs"
printf 'This request is not authorized to perform this operation using this permission.\nErrorCode:AuthorizationPermissionMismatch\n' \
  > "$STUB/barry-download-error"
assurance check rg-test
check "check with Barry when his log can't be downloaded: the download error, not a mismatch" \
  eval '[ "$code" -ne 0 ] && has "couldn.t download Barry.s log, audit.jsonl on the hive-barry-data share" \
   && has "ErrorCode:AuthorizationPermissionMismatch" && ! has barry-copy && has "http://patricia-copy isn.t an https URL"'

setup
echo '{"registry": {"value": "reg.azurecr.io"}}' > "$STUB/outputs"
assurance list rg-test
check "a template from before the weekly job: nothing to read" \
  eval '[ "$code" -ne 0 ] && has "predates the weekly evaluation" && ! grep -q "^storage" "$STUB/calls"'

[ "$fail" -eq 0 ] && echo "OK  assurance.sh checks passed"
exit "$fail"
