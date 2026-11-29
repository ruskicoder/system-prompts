#!/usr/bin/env bash
# In-house adapter of the prompt-orchestrator skill-distill pack. It replaces the upstream
# skills/skill-distill/adapters/codex.sh of https://github.com/sybil-solutions/skill-distill at
# commit 4c3b307096aea36ecd6cffddf52d1b415cf63d68, without its approval and sandbox bypass flag.
#
# Runs only inside the trial container that distill.py starts. Flags, checked on 2026-11-29:
#   The exec docs moved to https://developers.openai.com/codex/noninteractive and the sandbox docs to
#   https://developers.openai.com/codex/security (see https://github.com/openai/codex/blob/main/docs/exec.md).
#   Those pages could not be reached from the vetting session, so each flag was checked in the CLI
#   source at openai/codex commit 8b2a4a40a9fd10b7371ceaaf4d9b3d2cdcdef4df:
#   exec, --json, --skip-git-repo-check, --ignore-user-config, --ignore-rules:
#     https://github.com/openai/codex/blob/8b2a4a40a9fd10b7371ceaaf4d9b3d2cdcdef4df/codex-rs/exec/src/cli.rs
#   --sandbox workspace-write, -C, -m:
#     https://github.com/openai/codex/blob/8b2a4a40a9fd10b7371ceaaf4d9b3d2cdcdef4df/codex-rs/utils/cli/src/shared_options.rs
# The workspace-write sandbox uses bubblewrap and seccomp
# (https://github.com/openai/codex/blob/8b2a4a40a9fd10b7371ceaaf4d9b3d2cdcdef4df/codex-rs/linux-sandbox/README.md).
# The trial container drops every capability, so the inner sandbox can fail to start; the trial then
# fails visibly. No flag here turns the sandbox off.
# A local OpenAI-compatible server goes in --student-args, one -c override per word, for example
#   -c model_provider=local -c model_providers.local.name=local -c model_providers.local.base_url=http://host:8000/v1
set -uo pipefail
if [ "${SKILL_DISTILL_CONTAINER:-}" != 1 ] || [ "$PWD" != /work ]; then
  echo "codex.sh runs only inside the skill-distill trial container" >&2
  exit 3
fi
mkdir -p "$TRACE_DIR"
extra=()
if [ -s "${ARGS_FILE:-}" ]; then
  mapfile -t extra < "$ARGS_FILE"
fi
prompt=$(cat "$PROMPT_FILE")
codex exec --json --sandbox workspace-write --skip-git-repo-check --ignore-user-config --ignore-rules \
    -C "$WORKSPACE" -m "$MODEL" "${extra[@]}" "$prompt" \
  | tee "$TRACE_DIR/session.jsonl" \
  | python3 -c 'import sys,json
for l in sys.stdin:
    try: it=json.loads(l).get("item") or {}
    except Exception: continue
    t=it.get("type")
    if t=="agent_message": print("agent:",it.get("text","")[:400],flush=True)
    elif t=="command_execution" and "exit_code" in it: print("$",str(it.get("command"))[:200],"->",it.get("exit_code"),flush=True)'
exit "${PIPESTATUS[0]}"
