#!/usr/bin/env bash
# Installer checks. Used by CI; run locally from the repo root before shipping.
# 1. Syntax: every *.sh parses (bash -n), every *.py parses, and every *.ps1 parses with the
#    PowerShell language parser (needs pwsh; required in CI, skipped locally if missing).
# 2. Smoke: each hive installer runs end to end in a throwaway HOME and project dir, and
#    the workflows-hive engine resumes a run after a simulated crash.
#    Shell installers do a real install; Python installers run with --dry-run.
# Exit non-zero on any failure.
set -uo pipefail

root=$(git rev-parse --show-toplevel) || exit 1
cd "$root" || exit 1

fail=0
pass() { echo "ok    $1"; }
flunk() { echo "FAIL  $1"; fail=1; }

echo "== syntax"
while IFS= read -r -d '' f; do
  if bash -n "$f"; then pass "$f"; else flunk "$f"; fi
done < <(find . -type f -name '*.sh' -not -path './.git/*' -print0)

while IFS= read -r -d '' f; do
  if python3 -c 'import ast, sys; ast.parse(open(sys.argv[1]).read(), sys.argv[1])' "$f"; then
    pass "$f"
  else
    flunk "$f"
  fi
done < <(find . -type f -name '*.py' -not -path './.git/*' -print0)

# shellcheck disable=SC2016  # $-expressions are PowerShell, not shell
ps_parse='$e = $null; $null = [System.Management.Automation.Language.Parser]::ParseFile($env:PS1_FILE, [ref]$null, [ref]$e)
foreach ($x in $e) { "      line $($x.Extent.StartLineNumber): $($x.Message)" }
if ($e) { exit 1 }'
if command -v pwsh >/dev/null; then
  while IFS= read -r -d '' f; do
    if PS1_FILE="$f" pwsh -NoProfile -NonInteractive -Command "$ps_parse"; then pass "$f"; else flunk "$f"; fi
  done < <(find . -type f -name '*.ps1' -not -path './.git/*' -print0)
elif [ -n "${CI:-}" ]; then
  flunk "pwsh not found; CI must parse the *.ps1 installers"
else
  echo "skip  *.ps1 (pwsh not installed; CI checks them)"
fi

echo "== smoke"
# Snapshot with the real HOME so both sides see the same global git config (excludesFile).
real_home="$HOME"
repo_status() { HOME="$real_home" git status --porcelain; }
before=$(repo_status)
sandbox=$(mktemp -d)
card_pid=""
trap '[ -n "$card_pid" ] && { kill "$card_pid"; wait "$card_pid"; } 2>/dev/null; rm -rf "$sandbox"' EXIT
export HOME="$sandbox/home"
proj="$sandbox/proj"
mkdir -p "$HOME" "$proj"

# run LABEL CMD... — run an installer, show its output on failure
run() {
  local label="$1"; shift
  local out
  if out=$("$@" 2>&1); then pass "$label"; else flunk "$label"; printf '%s\n' "$out" | sed 's/^/      /'; fi
}

# Verify complete skill directories and the exact selection, not just any SKILL.md.
check_skills() {
  local label="$1" dest="$2"; shift 2
  local skill expected actual
  expected=$(printf '%s\n' "$@" | sort)
  actual=$(find "$dest" -mindepth 1 -maxdepth 1 -type d -exec basename {} \; 2>/dev/null | sort)
  if [ "$actual" = "$expected" ]; then pass "$label selection"; else flunk "$label selection"; fi
  for skill in "$@"; do
    if diff -r "hives/skills-hive/skills/$skill" "$dest/$skill" >/dev/null 2>&1; then
      pass "$label $skill contents"
    else
      flunk "$label $skill contents"
    fi
  done
}

# copy_house DIR — a minimal House (the harness registry and skills-hive) in DIR, so an
# install into the hive's own project paths stays out of the real checkout.
copy_house() {
  mkdir -p "$1/scripts" "$1/hives"
  cp harnesses.json "$1/"
  cp scripts/harnesses.py "$1/scripts/"
  cp -R hives/skills-hive "$1/hives/skills-hive"
}

copy_house "$sandbox/house"
skill_installer="$sandbox/house/hives/skills-hive/scripts/install.sh"
run "skills-hive default project install" bash "$skill_installer"
check_skills "skills-hive default project" "$sandbox/house/hives/skills-hive/.cursor/skills" barry discover-outcomes

run "skills-hive default global install" bash "$skill_installer" --global --harness grok-build --harness claude-code
for dest in "$HOME/.agents/skills" "$HOME/.claude/skills"; do
  check_skills "skills-hive default global $dest" "$dest" barry discover-outcomes
done

run "skills-hive explicit Barry install" bash "$skill_installer" --global --harness codex --skill barry
check_skills "skills-hive explicit Barry" "$(python3 scripts/harnesses.py path skills global codex)" barry discover-outcomes
# Each owner card's required references arrive with the installed skill.
run "skills-hive card references installed" python3 -B hives/skills-hive/scripts/skill_card.py installed "$(python3 scripts/harnesses.py path skills global codex)"

# Selecting the dependency explicitly, in either order, must not install it twice.
for first in barry discover-outcomes; do
  second=barry
  [ "$first" = barry ] && second=discover-outcomes
  dest_home="$sandbox/explicit-$first"
  out=$(HOME="$dest_home" bash "$skill_installer" --global --harness grok-build --skill "$first" --skill "$second" 2>&1); code=$?
  if [ "$code" -eq 0 ] && [ "$(printf '%s\n' "$out" | grep -c '^installed: discover-outcomes ->')" -eq 1 ]; then
    pass "skills-hive explicit dependency after $first installed once"
  else
    flunk "skills-hive explicit dependency after $first installed once"
    printf '%s\n' "$out" | sed 's/^/      /'
  fi
  check_skills "skills-hive explicit dependency after $first" "$dest_home/.agents/skills" barry discover-outcomes
done

for skill in patricia discover-outcomes; do
  dest_home="$sandbox/only-$skill"
  run "skills-hive $skill only" env HOME="$dest_home" bash "$skill_installer" --global --harness grok-build --skill "$skill"
  check_skills "skills-hive $skill only" "$dest_home/.agents/skills" "$skill"
done

# A damaged source must fail before installing Barry without its dependency.
copy_house "$sandbox/missing-dependency"
rm "$sandbox/missing-dependency/hives/skills-hive/skills/discover-outcomes/SKILL.md"
dest_home="$sandbox/missing-home"
out=$(HOME="$dest_home" bash "$sandbox/missing-dependency/hives/skills-hive/scripts/install.sh" --global --harness grok-build --skill barry 2>&1); code=$?
if [ "$code" -ne 0 ] && [ ! -e "$dest_home/.agents/skills/barry" ] \
  && printf '%s\n' "$out" | grep -q '^error: discover-outcomes '; then
  pass "skills-hive missing dependency fails before copying"
else
  flunk "skills-hive missing dependency fails before copying"
  printf '%s\n' "$out" | sed 's/^/      /'
fi

all_home="$sandbox/all-home"
run "skills-hive install.sh" \
  env HOME="$all_home" bash hives/skills-hive/scripts/install.sh --global --all --harness claude-code --harness grok-build
for dest in "$all_home/.claude/skills" "$all_home/.agents/skills"; do
  # shellcheck disable=SC2046  # skill directory names have no spaces
  check_skills "skills-hive all $dest" "$dest" $(ls hives/skills-hive/skills)
done

run "rules-hive install.sh" bash hives/rules-hive/scripts/install.sh --dir "$proj"
if [ -s "$proj/AGENTS.md" ]; then pass "rules-hive wrote AGENTS.md"; else flunk "rules-hive wrote no AGENTS.md"; fi

run "agents-hive install.py --dry-run" python3 hives/agents-hive/scripts/install.py --dir "$proj" --dry-run
# Local servers only; remote entries fetch their Server Card, tested offline below.
run "mcp-hive install.py --dry-run" python3 hives/mcp-hive/scripts/install.py --dir "$proj" --dry-run \
  --server filesystem --server git --server fetch

# mcp-hive Server Cards: serve an AI Catalog and a card from localhost, then resolve a
# registry entry through the catalog. The card requires a secret bearer token.
cards="$sandbox/cards"
mkdir -p "$cards/.well-known" "$sandbox/registry/demo"
cat > "$cards/card.json" <<'JSON'
{"$schema": "https://static.modelcontextprotocol.io/schemas/v1/server-card.schema.json",
 "name": "com.example/demo", "version": "1.0.0", "description": "Fixture card.",
 "remotes": [{"type": "streamable-http", "url": "https://demo.example.com/mcp",
   "headers": [{"name": "Authorization", "isRequired": true, "isSecret": true,
     "value": "Bearer {token}", "variables": {"token": {"isSecret": true}}}]}]}
JSON
python3 - "$cards" "$sandbox/port" <<'PY' &
import functools, http.server, sys
handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=sys.argv[1])
handler.func.log_message = lambda *a: None
srv = http.server.HTTPServer(("127.0.0.1", 0), handler)
open(sys.argv[2], "w").write(str(srv.server_port))
srv.serve_forever()
PY
card_pid=$!
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -s "$sandbox/port" ] && break; sleep 0.2; done
port=$(cat "$sandbox/port" 2>/dev/null)
printf '{"specVersion": "1.0", "entries": [{"identifier": "urn:air:localhost:mcp:demo",
  "type": "application/mcp-server-card+json", "url": "http://127.0.0.1:%s/card.json"}]}\n' \
  "$port" > "$cards/.well-known/ai-catalog.json"
printf '{"name": "demo", "description": "Fixture.", "discovery": {"catalog":
  "http://127.0.0.1:%s/.well-known/ai-catalog.json", "identifier": "urn:air:localhost:mcp:demo"}}\n' \
  "$port" > "$sandbox/registry/demo/mcp.json"
out=$(python3 hives/mcp-hive/scripts/install.py --servers-dir "$sandbox/registry" --dir "$proj" \
  --harness claude-code --dry-run 2>&1); code=$?
if [ "$code" -eq 0 ] && printf '%s\n' "$out" | grep -q '"url": "https://demo.example.com/mcp"' \
  && printf '%s\n' "$out" | grep -q 'Bearer ${DEMO_TOKEN}'; then
  pass "mcp-hive install.py resolves a Server Card through an AI Catalog"
else
  flunk "mcp-hive install.py resolves a Server Card through an AI Catalog"
  printf '%s\n' "$out" | sed 's/^/      /'
fi
# Antigravity's config documents no way to read the environment, so the header is left to set.
out=$(python3 hives/mcp-hive/scripts/install.py --servers-dir "$sandbox/registry" --dir "$proj" \
  --harness gemini-cli --dry-run 2>&1); code=$?
if [ "$code" -eq 0 ] && printf '%s\n' "$out" | grep -q '"serverUrl": "https://demo.example.com/mcp"' \
  && printf '%s\n' "$out" | grep -q 'set header Authorization by hand' \
  && ! printf '%s\n' "$out" | grep -q 'Bearer'; then
  pass "mcp-hive install.py leaves Antigravity's secret header to set by hand"
else
  flunk "mcp-hive install.py leaves Antigravity's secret header to set by hand"
  printf '%s\n' "$out" | sed 's/^/      /'
fi
out=$(python3 hives/mcp-hive/scripts/install.py --servers-dir "$sandbox/registry" --dir "$proj" \
  --harness devin-desktop --dry-run 2>&1); code=$?
if [ "$code" -eq 0 ] && printf '%s\n' "$out" | grep -q '"url": "https://demo.example.com/mcp"' \
  && printf '%s\n' "$out" | grep -q 'set header Authorization by hand' \
  && ! printf '%s\n' "$out" | grep -q 'Bearer'; then
  pass "mcp-hive install.py leaves Devin's secret header to set by hand"
else
  flunk "mcp-hive install.py leaves Devin's secret header to set by hand"
  printf '%s\n' "$out" | sed 's/^/      /'
fi
# Kiro reads ${NAME} from the environment in headers, so the header is written with the reference.
out=$(python3 hives/mcp-hive/scripts/install.py --servers-dir "$sandbox/registry" --dir "$proj" \
  --harness kiro --dry-run 2>&1); code=$?
if [ "$code" -eq 0 ] && printf '%s\n' "$out" | grep -q '"url": "https://demo.example.com/mcp"' \
  && printf '%s\n' "$out" | grep -q 'Bearer ${DEMO_TOKEN}' \
  && printf '%s\n' "$out" | grep -q '.kiro/settings/mcp.json'; then
  pass "mcp-hive install.py writes Kiro's header with an environment reference"
else
  flunk "mcp-hive install.py writes Kiro's header with an environment reference"
  printf '%s\n' "$out" | sed 's/^/      /'
fi
# Cline reads only a user-level file and passes headers through as written, so the header is
# left to set; a project install is skipped. HOME is the sandbox's, so no real file is read.
out=$(HOME="$sandbox/home" python3 hives/mcp-hive/scripts/install.py --servers-dir "$sandbox/registry" \
  --dir "$proj" --harness cline --global --dry-run 2>&1); code=$?
skip=$(python3 hives/mcp-hive/scripts/install.py --servers-dir "$sandbox/registry" --dir "$proj" \
  --harness cline --dry-run 2>&1)
if [ "$code" -eq 0 ] && printf '%s\n' "$out" | grep -q '"type": "streamableHttp"' \
  && printf '%s\n' "$out" | grep -q '.cline/data/settings/cline_mcp_settings.json' \
  && printf '%s\n' "$out" | grep -q 'set header Authorization by hand' \
  && ! printf '%s\n' "$out" | grep -q 'Bearer' \
  && printf '%s\n' "$skip" | grep -q 'skip: cline has no project MCP config'; then
  pass "mcp-hive install.py writes Cline's user-level file and leaves its secret header to set by hand"
else
  flunk "mcp-hive install.py writes Cline's user-level file and leaves its secret header to set by hand"
  printf '%s\n' "$out" "$skip" | sed 's/^/      /'
fi
# OpenCode nests servers under mcp.servers and reads {env:NAME} in headers; a header credential
# turns its default OAuth off.
out=$(python3 hives/mcp-hive/scripts/install.py --servers-dir "$sandbox/registry" --dir "$proj" \
  --harness opencode --dry-run 2>&1); code=$?
if [ "$code" -eq 0 ] && printf '%s\n' "$out" | grep -q 'opencode.json:' \
  && printf '%s\n' "$out" | python3 -c 'import json, sys
text = sys.stdin.read()
cfg = json.loads(text[text.index("{"):text.rindex("}") + 1])["mcp"]["servers"]["demo"]
assert cfg == {"type": "remote", "url": "https://demo.example.com/mcp", "oauth": False,
               "headers": {"Authorization": "Bearer {env:DEMO_TOKEN}"}}, cfg'; then
  pass "mcp-hive install.py writes OpenCode's nested servers with an environment reference"
else
  flunk "mcp-hive install.py writes OpenCode's nested servers with an environment reference"
  printf '%s\n' "$out" | sed 's/^/      /'
fi
# Goose substitutes ${NAME} in a header from the extension's env_keys, so the snippet keeps the
# reference and names the key.
out=$(python3 hives/mcp-hive/scripts/install.py --servers-dir "$sandbox/registry" --dir "$proj" \
  --harness goose --dry-run 2>&1); code=$?
if [ "$code" -eq 0 ] && printf '%s\n' "$out" | grep -q 'type: streamable_http' \
  && printf '%s\n' "$out" | grep -q 'uri: "https://demo.example.com/mcp"' \
  && printf '%s\n' "$out" | grep -q '"Authorization": "Bearer ${DEMO_TOKEN}"' \
  && printf '%s\n' "$out" | grep -q 'env_keys: \["DEMO_TOKEN"\]'; then
  pass "mcp-hive install.py prints Goose's extension with an environment reference"
else
  flunk "mcp-hive install.py prints Goose's extension with an environment reference"
  printf '%s\n' "$out" | sed 's/^/      /'
fi
# With no --scope, what a pack puts into the project takes the same approval check as
# --scope project (#478): without an approval named it's refused, with one it's held.
out=$(python3 hives/plugins-hive/scripts/install.py --dir "$proj" --hives-dir hives --dry-run 2>&1); code=$?
out2=$(python3 hives/plugins-hive/scripts/install.py --dir "$proj" --hives-dir hives --dry-run \
  --harness claude-code --use "CI smoke" --audience proj_ci --state-dir "$sandbox/approval/runs" 2>&1); code2=$?
if [ "$code" -eq 1 ] && printf '%s\n' "$out" | grep -q '^Refused: with no --scope' \
  && [ "$code2" -eq 1 ] && printf '%s\n' "$out2" | grep -q '^Held: werkrbee-core isn.t approved .* for project proj_ci'; then
  pass "plugins-hive install.py holds a no-scope install into a project like project scope"
else
  flunk "plugins-hive install.py holds a no-scope install into a project like project scope"
  printf '%s\n' "$out" "$out2" | sed 's/^/      /'
fi
# A project-scope install writes only an approved package: with an empty review queue the
# approval check holds it, says why, and nothing is written.
out=$(python3 hives/plugins-hive/scripts/install.py --scope project --dir "$proj" --hives-dir hives --dry-run \
  --harness claude-code --use "CI smoke" --audience proj_ci --state-dir "$sandbox/approval/runs" 2>&1); code=$?
if [ "$code" -eq 1 ] && printf '%s\n' "$out" | grep -q '^Held: werkrbee-core' \
  && printf '%s\n' "$out" | grep -q 'Refused: nothing was installed'; then
  pass "plugins-hive install.py --scope project holds an unapproved package"
else
  flunk "plugins-hive install.py --scope project holds an unapproved package"
  printf '%s\n' "$out" | sed 's/^/      /'
fi
# Without an approval, init.py creates the project without its pack and prints the
# project-scope install to run once a person approves it.
out=$(python3 hives/projects-hive/scripts/init.py --name ci-smoke --dir "$sandbox/new" --hives-dir hives --dry-run 2>&1); code=$?
if [ "$code" -eq 0 ] && printf '%s\n' "$out" | grep -q "werkrbee-core wasn't installed" \
  && printf '%s\n' "$out" | grep -q -- '--scope project'; then
  pass "projects-hive init.py --dry-run leaves an unapproved pack uninstalled"
else
  flunk "projects-hive init.py --dry-run leaves an unapproved pack uninstalled"
  printf '%s\n' "$out" | sed 's/^/      /'
fi
# knowledge-hive and workflows-hive: a real install into the sandbox project, then a second
# that must overwrite nothing.
run "knowledge-hive install.py --dry-run" \
  python3 hives/knowledge-hive/scripts/install.py --dir "$proj" --dry-run
run "knowledge-hive install.py" python3 hives/knowledge-hive/scripts/install.py --dir "$proj"
run "knowledge-hive install.py's knowledge/ checks clean" \
  python3 hives/knowledge-hive/scripts/check_knowledge.py "$proj/knowledge"
run "workflows-hive install.py --dry-run" \
  python3 hives/workflows-hive/scripts/install.py --dir "$proj" --workflow word-count --dry-run
run "workflows-hive install.py" \
  python3 hives/workflows-hive/scripts/install.py --dir "$proj" --workflow word-count
snapshot=$(find "$proj/knowledge" "$proj/workflows" -type f -exec cksum {} + | sort)
k_out=$(python3 hives/knowledge-hive/scripts/install.py --dir "$proj" 2>&1)
w_out=$(python3 hives/workflows-hive/scripts/install.py --dir "$proj" --workflow word-count 2>&1)
if [ "$snapshot" = "$(find "$proj/knowledge" "$proj/workflows" -type f -exec cksum {} + | sort)" ] \
  && printf '%s\n' "$k_out" | grep -q 'never overwritten' \
  && printf '%s\n' "$w_out" | grep -q 'never overwritten'; then
  pass "knowledge-hive and workflows-hive installers overwrite nothing a product has"
else
  flunk "knowledge-hive and workflows-hive installers overwrite nothing a product has"
  printf '%s\n' "$k_out" "$w_out" | sed 's/^/      /'
fi

# agents-hive: entra.sh plans before it asks, against a stubbed az.
run "agents-hive entra.sh plan and refusals (stubbed az)" \
  bash hives/agents-hive/deploy/azure/tests/entra_test.sh

# agents-hive: deploy.sh checks the passport, here and in Azure, role ids and models before
# its first what-if, sets the audit log's retention, and rolls back to an earlier passport
# version, against a stubbed az.
run "agents-hive deploy.sh promotion, role id, model and retention checks, and rollback (stubbed az)" \
  bash hives/agents-hive/deploy/azure/tests/deploy_test.sh

# agents-hive: assurance.sh answers the hosted review queue only at a terminal, and only
# while the share's audit log is unchanged, against a stubbed az.
run "agents-hive assurance.sh hosted queue answers (stubbed az)" \
  bash hives/agents-hive/deploy/azure/tests/assurance_test.sh

# agents-hive: verify_barry.sh deletes its client secret however it exits and approves only
# on a typed yes, against a stubbed az and a local stand-in for Barry and the token endpoint.
run "agents-hive verify_barry.sh secret cleanup and approval (stubbed az, local Barry)" \
  bash hives/agents-hive/deploy/azure/tests/verify_barry_test.sh

# agents-hive: audit_blob.py copies the audit log to an append blob only while the log
# still starts with the copy, render_config.py takes the prompt files the passport pins,
# the image holds every file the deployed passports name, and each agent's audit role in the
# compiled template is conditioned to its own blob.
run "agents-hive audit blob, config rendering, image contents and audit roles (fake Blob service)" \
  python3 -B -m unittest discover -s hives/agents-hive/deploy/azure/tests -p 'test_*.py'

# agents-hive: prices.sh reads the Retail Prices API's pages, against a stubbed curl.
run "agents-hive prices.sh lookup (stubbed curl)" \
  bash hives/agents-hive/deploy/azure/tests/prices_test.sh

# workflows-hive: crash after step 1, then resume must skip it and finish step 2.
runs="$sandbox/runs"
printf 'one two three\nfour five\n' > "$sandbox/words.txt"
wf() { python3 hives/workflows-hive/scripts/run.py --state-dir "$runs" "$@" 2>&1; }
# A person answers at a terminal, so answers run with a pseudo-terminal as stdin and stdout.
at_terminal() {
  python3 -c 'import os, pty, subprocess, sys
main, sub = pty.openpty()
p = subprocess.Popen(sys.argv[1:], stdin=sub, stdout=sub, stderr=sub)
os.close(sub)
out = b""
while True:
    try:
        chunk = os.read(main, 4096)
    except OSError:
        break
    if not chunk:
        break
    out += chunk
sys.stdout.write(out.decode(errors="replace").replace("\r\n", "\n"))
sys.exit(p.wait())' "$@"
}
wft() { at_terminal python3 hives/workflows-hive/scripts/run.py --state-dir "$runs" "$@" 2>&1; }
out=$(wf start word-count --input path="$sandbox/words.txt" --crash-after read); code=$?
run_id=$(printf '%s\n' "$out" | sed -n 's/^start \(run_[0-9a-f]*\).*/\1/p')
if [ "$code" -eq 75 ] && [ -n "$run_id" ]; then
  pass "workflows-hive run.py stops after step 1"
else
  flunk "workflows-hive run.py stops after step 1"; printf '%s\n' "$out" | sed 's/^/      /'
fi
out=$(wf resume "$run_id"); code=$?
if [ "$code" -eq 0 ] && printf '%s\n' "$out" | grep -q '^skip  read' \
  && printf '%s\n' "$out" | grep -q '"words": 5' && printf '%s\n' "$out" | grep -q '"tokens"'; then
  pass "workflows-hive run.py resumes at step 2 and reports result and cost"
else
  flunk "workflows-hive run.py resumes at step 2 and reports result and cost"
  printf '%s\n' "$out" | sed 's/^/      /'
fi

# workflows-hive: a step marked approval pauses the run, a restart keeps it paused, and
# only approve runs the step; deny fails the run without running it.
check_wf() {  # $1 = label, $2 = 1 if it holds; prints $out on failure
  if [ "$2" -eq 1 ]; then pass "$1"; else flunk "$1"; printf '%s\n' "$out" | sed 's/^/      /'; fi
}
holds() { if "$@" >/dev/null 2>&1; then echo 1; else echo 0; fi; }
out=$(wf start approved-word-count --input path="$sandbox/words.txt"); code=$?
run_id=$(printf '%s\n' "$out" | sed -n 's/^start \(run_[0-9a-f]*\).*/\1/p')
check_wf "workflows-hive run.py pauses before an approval step" "$(holds eval \
  '[ "$code" -eq 2 ] && printf "%s\n" "$out" | grep -q "\"status\": \"input_required\"" \
   && ! printf "%s\n" "$out" | grep -q "^run   count"')"
out=$(wf resume "$run_id"); code=$?
check_wf "workflows-hive run.py stays paused after a restart" "$(holds eval \
  '[ "$code" -eq 2 ] && ! printf "%s\n" "$out" | grep -q "^run   count"')"
out=$(wft approve "$run_id" --by ci); code=$?
check_wf "workflows-hive run.py runs the step once approved" "$(holds eval \
  '[ "$code" -eq 0 ] && printf "%s\n" "$out" | grep -q "^run   count" \
   && printf "%s\n" "$out" | grep -q "\"words\": 5" && grep -q "\"by\": \"ci\"" "$runs/$run_id.json"')"
out=$(wf start approved-word-count --input path="$sandbox/words.txt")
run_id=$(printf '%s\n' "$out" | sed -n 's/^start \(run_[0-9a-f]*\).*/\1/p')
out=$(wft deny "$run_id" --reason "not now" --by ci); code=$?
check_wf "workflows-hive run.py fails the run on deny, without running the step" "$(holds eval \
  '[ "$code" -eq 1 ] && printf "%s\n" "$out" | grep -q "approval denied by ci: not now" \
   && ! printf "%s\n" "$out" | grep -q "^run   count"')"

# workflows-hive: a step within its budget finishes; one past its seconds is stopped, one
# over its tokens fails the run with its cost still counted, and a budget above the
# worker's contract is refused before the run starts.
plans="$sandbox/plans"
mkdir -p "$plans/slow" "$plans/costly" "$plans/big" "$sandbox/contracts/count-words"
printf '%s\n' '{"name": "slow", "version": 1, "inputs": {"type": "object"}, "output": null,
  "steps": [{"id": "nap", "worker": "wait", "input": {"seconds": 10}, "budget": {"seconds": 1}}]}' \
  > "$plans/slow/workflow.json"
printf '%s\n' '{"name": "costly", "version": 1, "inputs": {"type": "object"}, "output": null,
  "steps": [{"id": "read", "worker": "read-text", "input": {"path": "${inputs.path}"},
    "budget": {"tokens": 2}}]}' > "$plans/costly/workflow.json"
printf '%s\n' '{"name": "big", "version": 1, "inputs": {"type": "object"}, "output": null,
  "steps": [{"id": "count", "worker": "count-words", "input": {"text": "a b"},
    "budget": {"tokens": 5000}}]}' > "$plans/big/workflow.json"
printf '%s\n' '{"budget": {"tokens": 1000}}' > "$sandbox/contracts/count-words/contract.json"
wfp() { wf --workflows-dir "$plans" --contracts-dir "$sandbox/contracts" "$@"; }
out=$(wf start budgeted-word-count --input path="$sandbox/words.txt"); code=$?
check_wf "workflows-hive run.py finishes steps within their budgets" "$(holds eval \
  '[ "$code" -eq 0 ] && printf "%s\n" "$out" | grep -q "\"words\": 5"')"
began=$SECONDS
out=$(wfp start slow); code=$?
check_wf "workflows-hive run.py stops a step past its seconds" "$(holds eval \
  '[ "$code" -eq 1 ] && [ $((SECONDS - began)) -lt 8 ] \
   && printf "%s\n" "$out" | grep -q "ran past its budget of 1 second\""')"
out=$(wfp start costly --input path="$sandbox/words.txt"); code=$?
check_wf "workflows-hive run.py fails a step over its tokens, still counting its cost" "$(holds eval \
  '[ "$code" -eq 1 ] && printf "%s\n" "$out" | grep -q "spent 6 tokens, over its budget of 2" \
   && printf "%s\n" "$out" | grep -q "\"tokens\": 6"')"
n=$(find "$runs" -name 'run_*.json' | wc -l)
out=$(wfp start big); code=$?
check_wf "workflows-hive run.py refuses a budget above its worker's contract" "$(holds eval \
  '[ "$code" -eq 1 ] && printf "%s\n" "$out" | grep -q "above the .count-words. contract" \
   && [ "$(find "$runs" -name "run_*.json" | wc -l)" -eq "$n" ]')"

# workflows-hive: a step's actions are decided by the approval policy. Under the Charter,
# a read runs and a push pauses, approval: false can't skip that pause and approval: true
# still forces one. Under lineup-etiquette, a bullpen call runs, a blast pauses showing
# its present items, and a message to someone who didn't opt in fails the run without
# running the step. An action no mandate allows is denied, and one outside the policy's
# vocabulary is refused before the run starts.
acts() {  # $1 = plan name, $2 = extra step fields, e.g. "actions": [...]
  mkdir -p "$plans/$1"
  printf '{"name": "%s", "version": 1, "inputs": {"type": "object"}, "output": null,
  "steps": [{"id": "count", "worker": "count-words", "input": {"text": "a b"}, %s}]}\n' \
    "$1" "$2" > "$plans/$1/workflow.json"
}
acts read '"actions": [{"action": "fs.read"}]'
acts write '"actions": [{"action": "fs.write"}]'
acts push '"actions": [{"action": "vcs.push"}]'
acts push-unflagged '"approval": false, "actions": [{"action": "vcs.push"}]'
acts read-flagged '"approval": true, "actions": [{"action": "fs.read"}]'
acts bullpen '"actions": [{"action": "message.send", "scope": {"channel": "sms", "audience": "bullpen"},
  "trigger": "bullpen.slot-opened", "facts": {"recipient.notifyOptIn": true}}]'
acts blast '"actions": [{"action": "message.send", "scope": {"channel": "sms", "audience": "group"},
  "facts": {"recipient.notifyOptIn": true}}]'
acts opted-out '"actions": [{"action": "message.send", "scope": {"channel": "sms", "audience": "group"},
  "facts": {"recipient.notifyOptIn": false}}]'
acts cancel '"actions": [{"action": "lineup.event.cancel", "facts": {"actor.role": "organizer"}}]'
lineup=hives/rules-hive/examples/lineup-etiquette/policy.json
read_only=hives/workflows-hive/tests/read-only-policy/policy.json
outcome() {  # $1 = label, $2 = expected exit, $3 = text the output must have; then start args
  local label="$1" want="$2" text="$3"; shift 3
  out=$(wfp start "$@"); code=$?
  check_wf "$label" "$(holds eval '[ "$code" -eq "$want" ] && printf "%s\n" "$out" | grep -qF -- "$text"')"
}
outcome "workflows-hive run.py runs a step the Charter allows" 0 '"status": "completed"' read
outcome "workflows-hive run.py pauses a step the Charter gates" 2 'needs approval under approve.vcs.push' push
run_id=$(printf '%s\n' "$out" | sed -n 's/^start \(run_[0-9a-f]*\).*/\1/p')
out=$(at_terminal python3 hives/workflows-hive/scripts/run.py --state-dir "$runs" \
  --workflows-dir "$plans" --contracts-dir "$sandbox/contracts" approve "$run_id" --by ci 2>&1); code=$?
check_wf "workflows-hive run.py runs a gated step once approved" "$(holds eval \
  '[ "$code" -eq 0 ] && printf "%s\n" "$out" | grep -q "^run   count"')"
outcome "workflows-hive run.py can't skip a gated step with approval: false" 2 \
  'needs approval under approve.vcs.push' push-unflagged
outcome "workflows-hive run.py still pauses on approval: true" 2 '"status": "input_required"' read-flagged
outcome "workflows-hive run.py runs a lineup bullpen call" 0 '"status": "completed"' bullpen --policy "$lineup"
outcome "workflows-hive run.py pauses a lineup blast, showing its present items" 2 \
  'under organizer.blast, showing message, recipient count, estimated cost' blast --policy "$lineup"
outcome "workflows-hive run.py fails a prohibited message without running the step" 1 \
  'message.send is prohibited by messages.opt-in-only' opted-out --policy "$lineup"
check_wf "workflows-hive run.py never ran the prohibited step" "$(holds eval \
  '! printf "%s\n" "$out" | grep -q "^run   count"')"
outcome "workflows-hive run.py denies an action no mandate allows" 1 \
  'fs.write is denied: no mandate' write --policy "$read_only"
outcome "workflows-hive run.py refuses an action outside the policy's vocabulary" 1 \
  "action 'lineup.event.cancel' isn't in" cancel

# workflows-hive: cancel ends a paused run at once, and the step never runs.
out=$(wf start approved-word-count --input path="$sandbox/words.txt")
run_id=$(printf '%s\n' "$out" | sed -n 's/^start \(run_[0-9a-f]*\).*/\1/p')
out=$(wf cancel "$run_id" --by ci); code=$?
check_wf "workflows-hive run.py cancels a paused run" "$(holds eval \
  '[ "$code" -eq 1 ] && printf "%s\n" "$out" | grep -q "\"status\": \"cancelled\"" \
   && printf "%s\n" "$out" | grep -q "cancelled by ci"')"
out=$(wft approve "$run_id" --by ci); code=$?
check_wf "workflows-hive run.py can't approve a cancelled run" "$(holds eval \
  '[ "$code" -eq 1 ] && ! printf "%s\n" "$out" | grep -q "^run   count"')"

# workflows-hive: a passport's never actions are prohibited before any mandate, an answer
# needs an actor ID, and every run above left a whole audit log that ends where each run
# record says it does.
outcome "workflows-hive run.py prohibits what a passport puts under never" 1 \
  'fs.write is prohibited by passport.patricia.never.fs.write' write --passport patricia
out=$(wf start approved-word-count --input path="$sandbox/words.txt")
run_id=$(printf '%s\n' "$out" | sed -n 's/^start \(run_[0-9a-f]*\).*/\1/p')
out=$(WORKFLOWS_HIVE_ACTOR= wft approve "$run_id"); code=$?
check_wf "workflows-hive run.py refuses an answer without an actor ID" "$(holds eval \
  '[ "$code" -eq 1 ] && printf "%s\n" "$out" | grep -q "needs an actor ID"')"

# workflows-hive: every pause is an item in the review queue. The queue lists it, refuses
# an answer without a terminal or with the wrong approval ID, and runs the step once a
# person approves it at a terminal. A pause unanswered for seven days expires and fails
# its run.
rq() { python3 hives/workflows-hive/scripts/review_queue.py --state-dir "$runs" "$@" 2>&1; }
out=$(wf start approved-word-count --input path="$sandbox/words.txt")
run_id=$(printf '%s\n' "$out" | sed -n 's/^start \(run_[0-9a-f]*\).*/\1/p')
item=$(sed -n 's/.*review_queue.py show \(sha256:[0-9a-f]*\).*/\1/p' <<<"$out")
out=$(rq list); code=$?
check_wf "workflows-hive review_queue.py lists a paused run's approval" "$(holds eval \
  '[ "$code" -eq 0 ] && [ -n "$item" ] && printf "%s\n" "$out" | grep -q "^${item:7:12}  approval    open .*$run_id"')"
out=$(rq approve "$item" --by ci < /dev/null); code=$?
check_wf "workflows-hive review_queue.py refuses to answer without a terminal" "$(holds eval \
  '[ "$code" -eq 1 ] && printf "%s\n" "$out" | grep -q "without an interactive terminal"')"
out=$(wft approve "$run_id" --by ci --id "sha256:$(printf '0%.0s' {1..64})"); code=$?
check_wf "workflows-hive run.py refuses an answer with the wrong approval ID" "$(holds eval \
  '[ "$code" -eq 1 ] && printf "%s\n" "$out" | grep -q "an answer answers only what was shown" \
   && ! printf "%s\n" "$out" | grep -q "^run   count"')"
out=$(at_terminal python3 hives/workflows-hive/scripts/review_queue.py --state-dir "$runs" \
  approve "${item:7:12}" --by ci 2>&1); code=$?
check_wf "workflows-hive review_queue.py approves at a terminal, and the step runs" "$(holds eval \
  '[ "$code" -eq 0 ] && printf "%s\n" "$out" | grep -q "^run   count" \
   && rq list --all | grep -q "^${item:7:12}  approval    answered"')"
out=$(wf start approved-word-count --input path="$sandbox/words.txt")
run_id=$(printf '%s\n' "$out" | sed -n 's/^start \(run_[0-9a-f]*\).*/\1/p')
python3 - "$runs/$run_id.json" <<'PY'
import json, sys
path = sys.argv[1]
run = json.load(open(path))
run["pending"]["expiresAt"] = "2000-01-01T00:00:00Z"  # as if seven days had passed
json.dump(run, open(path, "w"))
PY
out=$(rq list); code=$?
check_wf "workflows-hive review_queue.py expires a pause past seven days, failing its run" "$(holds eval \
  '[ "$code" -eq 0 ] && printf "%s\n" "$out" | grep -q "^expire $run_id" \
   && ! printf "%s\n" "$out" | grep -q "open .*$run_id" \
   && grep -q "expired unanswered" "$runs/$run_id.json" && rq list --all | grep -q "expired"')"

out=$(python3 hives/knowledge-hive/scripts/check_audit.py "$sandbox/audit.jsonl" --runs "$runs" 2>&1); code=$?
check_wf "workflows-hive run.py leaves a whole audit log" "$(holds eval '[ "$code" -eq 0 ]')"

# workflows-hive: the engine as a library, with open runs that grow, model turns, crashes
# mid-turn and mid-step, and cancel.
# -B: no __pycache__ left in the repo.
run "workflows-hive engine library tests" python3 -B -m unittest discover -s hives/workflows-hive/tests
# agents-hive: passports only narrow their contracts, pins match, cards link them, and the
# trust evaluation judges drift and gates promotion.
run "agents-hive passport and trust evaluation tests" python3 -B -m unittest discover -s hives/agents-hive/tests
# skills-hive: owner cards, harness start profiles, simulated selection and handoffs.
run "skills-hive owner card tests" python3 -B -m unittest discover -s hives/skills-hive/tests
# rules-hive: the policy checker on a product's own policies, extending the pinned Charter.
run "rules-hive product policy tests" python3 -B -m unittest discover -s hives/rules-hive/tests
# plugins-hive: a pack's knowledge and workflows install into a product and overwrite nothing.
run "plugins-hive pack install tests" python3 -B -m unittest discover -s hives/plugins-hive/tests
# projects-hive: a scaffold installs its pack into the project for the named harness, never home.
run "projects-hive scaffold tests" python3 -B -m unittest discover -s hives/projects-hive/tests
# mcp-hive: why filesystem and git don't carry in a package, and the install still fills in the workspace.
run "mcp-hive packaging tests" python3 -B -m unittest discover -s hives/mcp-hive/tests
# The harness registry: a matrix row's claims name their evidence, and the table is current.
run "harness registry tests" python3 -B -m unittest discover -s scripts/tests
# Harness conformance: install the House for every harness with install paths, from a copy
# in the sandbox, and find each file where harnesses.json says it lands. A missing file fails
# a pro-code harness in the ten; for any other harness it's a note.
out=$(python3 -B scripts/harnesses.py conformance "$sandbox/conformance" 2>&1); code=$?
if [ "$code" -eq 0 ]; then pass "harness conformance"; else flunk "harness conformance"; fi
printf '%s\n' "$out" | sed 's/^/      /'
# knowledge-hive: the audit log's hash rules, and the verifier's reports and anchors.
run "knowledge-hive audit log and outcome report tests" python3 -B -m unittest discover -s hives/knowledge-hive/tests
# observability-hive: the signal contract's rules, migrations and trust-boundary helpers.
run "observability-hive signal contract tests" python3 -B -m unittest discover -s hives/observability-hive/tests

if [ "$(repo_status)" != "$before" ]; then
  flunk "installers left changes in the repo"; repo_status | sed 's/^/      /'
fi

[ "$fail" -eq 0 ] && echo "OK  installer checks passed"
exit "$fail"
