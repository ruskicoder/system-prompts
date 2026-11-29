Pack branch head: cloud/pack-skill-distill at 60e6790361417159fa47ff113e104e2e9176e157

# Report: opt-in pack skill-distill (2026-11-29, round 2)

Branch `cloud/pack-skill-distill` of ruskicoder/system-prompts, from master `2982a85`, two commits:
`60a803f` (the pack) and `60e6790` (leader answers of 2026-11-29).
Source: sybil-solutions/skill-distill at `4c3b307096aea36ecd6cffddf52d1b415cf63d68` (MIT, 14 files), cloned with
hooks off and read as text. Nothing from the upstream repository was run.

## Leader answers, result per item

| Answer | Result | Evidence |
|---|---|---|
| 1. Vet rootful docker | Refused, with the reason in the error and in SKILL.md ("Trial boundary") | Threat analysis below; live probes on the local rootful daemon |
| 2. Codex, my call | Codex adapter withdrawn; `init` refuses `codex:` as a student. Codex logs still work as a reference session | Live: `codex sandbox` in the hardened container fails with `bwrap: No permissions to create a new namespace` |
| 3. Non-Claude student | `adapters/opencode.sh` re-authored for opencode 1.19.6, no `--auto`; parser added to `extract_session.py` | Live trial in the container against a stub endpoint, through the proxy, trace parsed |
| 4. CI tests | Not changed here; separate PR later | |

## Threat analysis: rootful docker daemon

The setup under review: rootful dockerd; the student container runs as uid 1000 with `--cap-drop=ALL`,
`--security-opt no-new-privileges`, `--read-only`, tmpfs `/home` and `/tmp`, pids, memory and cpus limits, one
bind mount (`/work`), and an `--internal` network. Probes ran from that container on the local daemon
(docker 29.9.3, cgroup v1, default seccomp).

| Path | Rootful result (live) | Rootless (podman, docker) | Same boundary? |
|---|---|---|---|
| Daemon socket | `/var/run/docker.sock`, `/run/docker.sock` and the containerd socket are absent in the container | Same | Yes |
| Docker API over TCP on the gateway (2375, 2376) | Refused on this host (no TCP listener configured) | Not on the rootless network | Yes here, but it depends on the daemon config of the host |
| Host services on the gateway address | A host service bound to `0.0.0.0:18090` answered at `172.18.0.1:18090` from the internal network, with no proxy hop and no log line. A service on `127.0.0.1` was refused | The gateway lives in the rootless network namespace, so host services are not on it (inferred, not run here) | **No**: design point 5 says every other host is refused and logged |
| Other routes | `1.1.1.1:443` and the host's own address: `ENETUNREACH` | Same (internal network) | Yes |
| Capabilities and privilege gain | `CapEff` and `CapBnd` 0, `NoNewPrivs` 1, `Seccomp` 2 | Same | Yes |
| Kernel escape blast radius | `/proc/self/uid_map` is `0 0 4294967295`: container ids are host ids, so an escape to container root is host root | Container ids map to the user's subordinate range; an escape lands as the unprivileged user | **No** |
| Bind mount ownership | A file the student created in `/work` is owned by host uid 1000, which on a multi-user host is another person's account | Owned by the running user (podman `keep-id`) | **No** |
| Mounts | Only `/work`; root filesystem read-only | Same | Yes |

Verdict: a rootful daemon does not meet the same boundary. Two gaps are open by design of the rootful bridge,
and per-host firewall rules or `userns-remap` would be needed to close them. `distill.py` cannot set those up
or check them. `find_runtime()` keeps refusing, and the error now names the reason. Live: `distill.py trial`
on this daemon exits 1 with that message and creates no iteration.

## Codex decision

Inside the hardened container, `codex sandbox -c sandbox_mode="workspace-write" -- sh -c ...` (codex-cli 0.171.0)
exits 1 with `bwrap: No permissions to create a new namespace`. The same happens under the default docker profile
without the hardening flags. Codex workspace-write uses bubblewrap, which needs unprivileged user namespaces, and the
container's seccomp profile denies them. The only way around is `--dangerously-bypass-approvals-and-sandbox` or
`danger-full-access`, which the design forbids. Decision: withdraw the adapter and drop codex from the image.
Under rootless podman's default seccomp profile, the result is unverified (no podman here).

## opencode student

- `opencode run --dir /work --format json --model <provider/model> "<prompt>"`, with no `--auto`. In
  `run.ts` at v1.19.6, a request that would ask is auto-rejected unless `--auto` is given.
- `OPENCODE_PERMISSION` allowlist: read, edit, glob, grep, list, bash, todowrite and todoread are allowed. Everything
  else asks and is therefore rejected. external_directory, webfetch, websearch, skill and question are denied.
- `OPENCODE_DISABLE_AUTOUPDATE`, `_MODELS_FETCH`, `_LSP_DOWNLOAD`, `_CLAUDE_CODE`, `_DEFAULT_PLUGINS`,
  `_TERMINAL_TITLE` set. Provider config arrives as `OPENCODE_CONFIG_CONTENT` through the 0600 env file.
- Live trial (test image: the pinned base plus opencode-linux-x64 1.19.6 and the adapters; run with
  `launch_trial` and `finish_trial` from `distill.py`, the rootless gate bypassed for the test only):
  - stub OpenAI-compatible server on host `127.0.0.1:18555`, which the container can reach only through the proxy;
  - proxy log: 3 `ALLOWED POST 127.0.0.1:18555`, `REFUSED CONNECT registry.npmjs.org:443`,
    `REFUSED CONNECT github.com:443` (opencode's own fetches, refused and logged);
  - the student called `write`, `/work/hello.txt` holds `hi`, final text `DONE`, exit 0;
  - `extract_session.py` detected format `opencode`: 1 tool call, 0 errors, files written `/work/hello.txt`;
  - `run.sh` holds the key name `OPENCODE_CONFIG_CONTENT` and no value.

## Acceptance list, rerun on `60e6790`

| Check | Result |
|---|---|
| Quality job of `prompt-orchestrator-ci.yml` (generated integrations, `validate_skills.py`, `validate_packs.py`, `generate_installers.py --check`, `shellcheck -s bash install/install.sh`, unit test list with `/usr/bin` first on PATH) | All pass. PowerShell parse step not run (no pwsh here); the pack has no `.ps1` |
| Gate: `check.py rules`, `prose`, `attribution`, `secrets`, `unicode`, `commits`, `models` on `origin/master..60e6790` | 21 rules; 0 gate findings in each check; 63 prose advisories, none in `packs/skill-distill` (all on pre-existing README lines) |
| Pack unit tests (`tests/test_distill.py`) | 33 tests, OK (adds codex refusal, no bypass flag on adapter command lines, opencode parser) |
| `python3 -m py_compile` on each `.py` in the pack | OK |
| `bash -n` and `shellcheck -s bash` on `claude.sh`, `omp.sh`, `opencode.sh` | OK |
| Own scan of `packs/skill-distill` for em dash outside code fences, hidden, bidi and control characters | 0 findings |
| `packs install` then `packs remove` in a temporary HOME, tools claude, codex, opencode, cursor, gemini, modes skills and mcp | Exit 0 each; HOME identical before install and after removal |
| Live boundary check on the docker daemon (uid, empty /home and /tmp, read-only root, CapEff 0, NoNewPrivs 1, proxy allow 200 and refuse 403 with log, no direct route, stop then kill on timeout) | All as designed |
| Live opencode trial | Pass (section above) |
| Live refusals | `trial` on the rootful daemon exits 1 with the reason; `init --student codex:...` exits 1 |

## Unverified or open

- Rootless podman and rootless docker were not run here. Open items there: the proxy in the rootless network namespace
  (`podman unshare --rootless-netns`; `nsenter -U --preserve-credentials -n -t <docker.pid>`), the gateway
  reachability, and that host services are not on the rootless gateway. docs.podman.io and docs.docker.com did not
  resolve from this session.
- Full image build not finished here: `apt-get` inside the build cannot resolve deb.debian.org in this sandbox. The base
  image pulls by digest; opencode, codex and the base image were tested from host-installed packages.
- Claude `--setting-sources ""`: an empty value is documented for the SDK option only.
- omp and HTTPS_PROXY: not documented in the pages read; not tested live (bun is needed and was not installed here).
- Rootless docker file ownership and the 0777 workaround, `git archive` export attributes, and host-side `--setup`
  stand as in round 1.

## Decisions taken without asking

- Rootful daemons stay refused (threat analysis above).
- Codex is withdrawn as a student, rather than shipped as an adapter that always fails.
- opencode gets an explicit `OPENCODE_PERMISSION` allowlist in place of its permissive defaults.
- `extract_session.py` moves from verbatim to modified, for the opencode parser (NOTICE updated).
