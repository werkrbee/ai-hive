#!/usr/bin/env bash
# Validate the repo's portable artifacts. Used by CI and the Claude Code PostToolUse hook.
# Checks every SKILL.md for YAML frontmatter with the required keys, every skills-hive
# owner card against its skill and the harness start profiles, every AGENTS.md
# for a top-level heading, every agents-hive execution contract against its schema,
# every agents-hive passport against its schema, contract and pins, every agents-hive
# team against its schema, its members' passports and its results, every agents-hive
# A2A Agent Card against the A2A spec, every rules-hive approval policy against its
# schema and its cases, every agents-hive caller registration against its policy and its
# cases, every plugins-hive pack against its schema and the hives, knowledge-hive's template and examples, and observability-hive's signal examples.
# Fails if no SKILL.md is found at all (e.g. hives not checked out).
# Exit non-zero on any failure (the hook tolerates failures; CI does not).
set -uo pipefail

root=$(git rev-parse --show-toplevel) || exit 1
cd "$root" || exit 1

fail=0
skills=0
agents=0

check_frontmatter() {
  local file="$1"; shift
  local keys=("$@")
  # frontmatter must start on line 1 with '---'
  if [ "$(head -1 "$file")" != "---" ]; then
    echo "FAIL  $file: missing YAML frontmatter (no leading ---)"; fail=1; return
  fi
  local fm
  fm="$(awk 'NR==1{next} /^---[[:space:]]*$/{exit} {print}' "$file")"
  for key in "${keys[@]}"; do
    if ! printf '%s\n' "$fm" | grep -qE "^${key}:"; then
      echo "FAIL  $file: frontmatter missing '${key}'"; fail=1
    fi
  done
}

while IFS= read -r -d '' f; do
  skills=$((skills + 1))
  check_frontmatter "$f" name description
done < <(find . -path ./.git -prune -o -type f -name 'SKILL.md' -print0)

# AGENTS.md files are instruction docs; require a top-level heading, not frontmatter.
while IFS= read -r -d '' f; do
  agents=$((agents + 1))
  if ! grep -qE '^#[[:space:]]' "$f"; then
    echo "FAIL  $f: AGENTS.md has no top-level heading"; fail=1
  fi
done < <(find . -path ./.git -prune -o -type f -name 'AGENTS.md' -print0)

# The root AGENTS.md is the repo's context; CLAUDE.md imports it and repeats none of it.
if ! grep -qxF '@AGENTS.md' CLAUDE.md; then
  echo "FAIL  CLAUDE.md: doesn't import AGENTS.md (a line reading @AGENTS.md)"; fail=1
fi
while IFS= read -r heading; do
  if grep -qxF "$heading" AGENTS.md; then
    echo "FAIL  CLAUDE.md: repeats AGENTS.md's section \"$heading\"; keep it in AGENTS.md"; fail=1
  fi
done < <(grep -E '^##+[[:space:]]' CLAUDE.md)

# Execution contracts: the validator prints its own FAIL lines.
if ! contracts_out=$(python3 hives/agents-hive/scripts/validate_contracts.py); then
  printf '%s\n' "$contracts_out"; fail=1
fi

# Passports: schema, narrowing against the contract, and pinned digests.
if ! passports_out=$(python3 hives/agents-hive/scripts/validate_passports.py); then
  printf '%s\n' "$passports_out"; fail=1
fi

# Approvers' keys: one opaque actor ID, its namespaces and a key to a line, and no comment.
if ! approvers_out=$(python3 hives/workflows-hive/scripts/signed_answers.py); then
  printf '%s\n' "$approvers_out"; fail=1
fi

# Teams: schema, each member's pinned passport, routes, tools, links and limits, and results.
if ! teams_out=$(python3 hives/agents-hive/scripts/team.py validate); then
  printf '%s\n' "$teams_out"; fail=1
fi

# Quality evaluations: schema, pins, roles, held-out tasks kept apart, and results.
if ! quality_out=$(python3 hives/agents-hive/scripts/quality.py validate); then
  printf '%s\n' "$quality_out"; fail=1
fi

# Skill owner cards: facts read from SKILL.md, harness start profiles, references, and
# simulated selection and handoff evidence that still reproduces.
if ! skill_cards_out=$(python3 -B hives/skills-hive/scripts/skill_card.py check); then
  printf '%s\n' "$skill_cards_out"; fail=1
fi

# A2A Agent Cards: rendered from their sources and contracts, then checked.
if ! cards_out=$(python3 hives/agents-hive/scripts/agent_card.py --check); then
  printf '%s\n' "$cards_out"; fail=1
fi

# OpenAPI documents for A2A's HTTP+JSON binding: rendered from each contract, then checked.
if ! openapi_out=$(python3 hives/agents-hive/scripts/openapi.py --check); then
  printf '%s\n' "$openapi_out"; fail=1
fi

# Approval policies: schema, vocabulary and the decisions in each cases.json.
if ! policies_out=$(python3 hives/rules-hive/scripts/check_policy.py); then
  printf '%s\n' "$policies_out"; fail=1
fi

# Caller registrations: tool-to-action maps, fact sources and the decisions in each cases.json.
if ! registrations_out=$(python3 hives/agents-hive/scripts/registrations.py); then
  printf '%s\n' "$registrations_out"; fail=1
fi

# plugins-hive packs: the schema, and every skill, ruleset, server, persona, plan and
# harness a pack names. Internal structure only.
if ! packs_out=$(python3 -B hives/plugins-hive/scripts/check_pack.py); then
  printf '%s\n' "$packs_out"; fail=1
fi
# plugins-hive: the pinned Agent Plugins schemas match their digests, and every export target
# claims support only with sources and a date.
if ! export_out=$(python3 -B hives/plugins-hive/scripts/export_pack.py --check); then
  printf '%s\n' "$export_out"; fail=1
fi
# plugins-hive: every pack's release records, in knowledge-hive's results format.
if ! releases_out=$(python3 -B hives/plugins-hive/scripts/package_approval.py check); then
  printf '%s\n' "$releases_out"; fail=1
fi

# knowledge-hive: the template and worked examples against the format in DESIGN.md.
if ! knowledge_out=$(python3 hives/knowledge-hive/scripts/check_knowledge.py); then
  printf '%s\n' "$knowledge_out"; fail=1
fi

# observability-hive: the signal examples pass, and every invalid one is refused for its reason.
if ! signals_out=$(python3 -B hives/observability-hive/scripts/check_signals.py); then
  printf '%s\n' "$signals_out"; fail=1
fi

if [ "$skills" -eq 0 ]; then
  echo "FAIL  no SKILL.md found — are the hives checked out?"; fail=1
fi

if [ "$fail" -eq 0 ]; then
  echo "OK  ${skills} SKILL.md and ${agents} AGENTS.md artifacts valid; ${contracts_out#OK  }; ${passports_out#OK  }; ${approvers_out#OK  }; ${teams_out#OK  }; ${quality_out#OK  }; ${skill_cards_out#OK  }; ${cards_out#OK  }; ${openapi_out#OK  }; ${policies_out#OK  }; ${registrations_out#OK  }; ${packs_out#OK  }; ${export_out#OK  }; ${releases_out#OK  }; ${knowledge_out#OK  }; ${signals_out#OK  }"
fi
exit "$fail"
