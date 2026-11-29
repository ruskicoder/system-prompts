# Harness adapters

Each adapter runs one headless agent session and exits. `distill.py trial` calls it inside the trial
container (`/opt/skill-distill/adapters/` in the image built from `../Containerfile`), with `/work` as the
only mount. Follow a trial with `distill.py status` and `stdout.log` in the trial folder. An adapter
refuses to start outside the container.

Environment passed in:

| var | meaning |
|---|---|
| `WORKSPACE` | fresh copy of the starting state; the agent's cwd |
| `PROMPT_FILE` | the original task prompt plus the line that points at the skill |
| `MODEL` | model id in the harness's own syntax |
| `TRACE_DIR` | where the adapter must leave `session.jsonl` (any format `extract_session.py` reads) |
| `ARGS_FILE` | extra flags from `init --student-args`, one word per line; the adapter reads them into an array (provider config, thinking level, ...) |

Contract: write the harness's session log to `$TRACE_DIR/session.jsonl`, stream human-readable output to
stdout, and exit with the harness's exit code. Quote every expansion, and pass no flag that skips the
harness's permission checks or sandbox. Turn off the user's global context files and skills where
the harness allows it, so the only instructions the student gets are the prompt and the skill under test.

The adapters are `claude.sh`, `omp.sh` and `opencode.sh`. The codex adapter is withdrawn: its sandbox
cannot start inside the trial container, and the only way around is a bypass flag.

Adding a harness: copy `omp.sh`, change the command, pin the harness CLI by version in `../Containerfile`,
add the adapter name to `ADAPTER_NAMES` and `IMAGE_FILES` in `../scripts/distill.py`, and check that
`extract_session.py` reads the log (add a parser there if it doesn't).
