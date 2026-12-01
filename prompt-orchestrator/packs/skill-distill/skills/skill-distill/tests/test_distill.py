# In-house tests of the prompt-orchestrator skill-distill pack for scripts/distill.py.
# Standard library only. Run from the skill folder:
#   python3 -B -m unittest discover -s tests -t tests
# No container runtime is needed: SKILL_DISTILL_RUNTIME points at a stub that records its argv.
from __future__ import annotations

import json
import os
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL / "scripts"))
import distill  # noqa: E402

STUB = r'''#!{python}
import json, os, sys, time
args = sys.argv[1:]
rec = {{"argv": args}}
if args[:1] == ["run"] and "--env-file" in args:
    p = args[args.index("--env-file") + 1]
    rec["env_file_exists"] = os.path.exists(p)
    if os.path.exists(p):
        rec["env_file_mode"] = oct(os.stat(p).st_mode & 0o777)
        rec["env_dir_mode"] = oct(os.stat(os.path.dirname(p)).st_mode & 0o777)
        rec["env_keys"] = [l.split("=", 1)[0] for l in open(p).read().splitlines()]
with open(os.environ["STUB_LOG"], "a") as f:
    f.write(json.dumps(rec) + "\n")
if args[:1] == ["unshare"]:
    os.execvp(args[2], args[2:])
if args[:1] == ["info"]:
    if os.environ.get("STUB_ROOTLESS", "1") != "1":
        print("false" if "Rootless" in args[-1] else "[]")
    else:
        print("true" if "Rootless" in args[-1] else '["name=seccomp","name=rootless"]')
elif args[:2] == ["network", "inspect"]:
    print("127.0.0.1")
elif args[:1] == ["run"]:
    print("0123456789abcdef")
elif args[:1] == ["wait"]:
    time.sleep(float(os.environ.get("STUB_WAIT_SLEEP", "0")))
    print(os.environ.get("STUB_EXIT", "0"))
sys.exit(0)
'''


def sh(*args, cwd=None):
    env = {**os.environ, **distill.GIT_ENV}
    r = subprocess.run(list(args), cwd=cwd, env=env, capture_output=True, text=True)
    if r.returncode:
        raise AssertionError(f"{args}: {r.stderr}")
    return r.stdout.strip()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sd-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.log = self.tmp / "stub.log"
        stub = self.tmp / "stub-runtime"
        stub.write_text(STUB.format(python=sys.executable))
        stub.chmod(0o755)
        self.stub = stub
        self.old_env = dict(os.environ)
        self.addCleanup(self.restore_env)
        os.environ.update({"SKILL_DISTILL_RUNTIME": str(stub), "SKILL_DISTILL_RUNTIME_KIND": "podman",
                           "STUB_LOG": str(self.log), "SKILL_DISTILL_SLOTS": str(self.tmp / "slots")})

    def restore_env(self):
        os.environ.clear()
        os.environ.update(self.old_env)

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def make_repo(self):
        src = self.tmp / "src"
        src.mkdir()
        sh("git", "init", "-q", "-b", "main", str(src))
        (src / "README.md").write_text("start\n")
        (src / "lib").mkdir()
        (src / "lib" / "a.txt").write_text("a\n")
        sh("git", *distill.GIT_SAFE, "-C", str(src), "add", "-A")
        sh("git", *distill.GIT_SAFE, "-C", str(src), "commit", "-q", "-m", "start")
        start = sh("git", "-C", str(src), "rev-parse", "HEAD")
        (src / "ANSWER.txt").write_text("the reference answer\n")
        sh("git", *distill.GIT_SAFE, "-C", str(src), "add", "-A")
        sh("git", *distill.GIT_SAFE, "-C", str(src), "commit", "-q", "-m", "answer")
        sh("git", "-C", str(src), "branch", "reference-answer")
        answer_blob = sh("git", "-C", str(src), "rev-parse", "HEAD:ANSWER.txt")
        return src, start, answer_blob

    def init_run(self, model="local/model-x", env=("SECRET_TOKEN",), extra=()):
        src, start, _ = self.make_repo()
        prompt = self.tmp / "prompt.md"
        prompt.write_text("Build the thing.\n")
        run = self.tmp / "runs" / "task"
        argv = ["init", str(run), "--prompt", str(prompt), "--student", f"omp:{model}",
                "--base", f"{src}@{start}", "--endpoint", "api.example.com", *extra]
        for e in env:
            argv += ["--env", e]
        distill.main(argv)
        return run


class NameAndRmtreeTests(Base):
    def test_name_pattern(self):
        for ok in ("a", "reproduce-task", "x" * 64, "0-a"):
            self.assertEqual(ok, distill.validate_name(ok))
        for bad in ("", "-a", "A", "a_b", "a/b", "../x", "x" * 65, "a b", "a\n"):
            with self.assertRaises(SystemExit):
                distill.validate_name(bad)

    def test_init_rejects_bad_name(self):
        with self.assertRaises(SystemExit):
            self.init_run(extra=("--name", "../../etc"))

    def test_rmtree_guard(self):
        run = self.tmp / "run"
        (run / "final" / "skill").mkdir(parents=True)
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("keep")
        distill.safe_rmtree(run / "final" / "skill", run)
        self.assertFalse((run / "final" / "skill").exists())
        with self.assertRaises(SystemExit):
            distill.safe_rmtree(outside, run)
        with self.assertRaises(SystemExit):
            distill.safe_rmtree(run / ".." / "outside", run)
        with self.assertRaises(SystemExit):
            distill.safe_rmtree(run, run)
        (run / "final").mkdir(exist_ok=True)
        os.symlink(outside, run / "final" / "link")
        with self.assertRaises(SystemExit):
            distill.safe_rmtree(run / "final" / "link", run)
        self.assertTrue((outside / "keep.txt").exists())


class WorkspaceTests(Base):
    def test_only_the_start_tree_is_reachable(self):
        src, start, answer_blob = self.make_repo()
        ws = self.tmp / "ws"
        distill.make_workspace({"base": {"kind": "git", "path": str(src), "ref": start}}, ws)
        refs = sh("git", "-C", str(ws), "for-each-ref", "--format=%(refname)").splitlines()
        self.assertEqual(["refs/heads/trial"], refs)
        self.assertEqual("trial", sh("git", "-C", str(ws), "branch", "--show-current"))
        self.assertEqual(sh("git", "-C", str(src), "rev-parse", f"{start}^{{tree}}"),
                         sh("git", "-C", str(ws), "rev-parse", "HEAD^{tree}"))
        self.assertEqual("1", sh("git", "-C", str(ws), "rev-list", "--count", "--all"))
        self.assertEqual("", sh("git", "-C", str(ws), "remote"))
        self.assertEqual("", sh("git", "-C", str(ws), "reflog", "show", "--all"))
        self.assertFalse((ws / ".git" / "logs").exists())
        self.assertFalse((ws / ".git" / "packed-refs").exists())
        stored = set(sh("git", "-C", str(ws), "cat-file", "--batch-all-objects",
                        "--batch-check=%(objectname)").split())
        reachable = {line.split()[0] for line in sh("git", "-C", str(ws), "rev-list", "--objects", "--all").splitlines()}
        self.assertEqual(stored, reachable)
        self.assertNotIn(answer_blob, stored)
        self.assertFalse((ws / "ANSWER.txt").exists())
        self.assertEqual("false", sh("git", "-C", str(ws), "config", "core.logAllRefUpdates"))

    def test_empty_base(self):
        ws = self.tmp / "ws"
        distill.make_workspace({"base": {"kind": "empty"}}, ws)
        self.assertEqual(["refs/heads/trial"],
                         sh("git", "-C", str(ws), "for-each-ref", "--format=%(refname)").splitlines())
        self.assertEqual("1", sh("git", "-C", str(ws), "rev-list", "--count", "--all"))


class SecretTests(Base):
    def test_env_file_mode_and_removal(self):
        path = distill.write_env_file({"A_KEY": "s3cret"})
        self.assertEqual(0o600, stat.S_IMODE(path.stat().st_mode))
        self.assertEqual(0o700, stat.S_IMODE(path.parent.stat().st_mode))
        self.assertEqual("A_KEY=s3cret\n", path.read_text())
        distill.remove_env_file(path)
        self.assertFalse(path.exists())
        self.assertFalse(path.parent.exists())

    def test_bad_values_and_reserved_keys(self):
        with self.assertRaises(SystemExit):
            distill.resolve_env([], ["A=line\nbreak"])
        with self.assertRaises(SystemExit):
            distill.resolve_env([], ["HTTPS_PROXY=http://evil"])
        with self.assertRaises(SystemExit):
            distill.resolve_env(["MISSING_KEY_XYZ"], [])

    def test_values_stay_out_of_run_json_and_run_sh(self):
        secret = "sk-value-that-must-not-leak-1234"
        run = self.init_run(env=(f"SECRET_TOKEN={secret}",))
        cfg_text = (run / "run.json").read_text()
        self.assertIn("SECRET_TOKEN", cfg_text)
        self.assertNotIn(secret, cfg_text)
        self.assertNotIn("TRACK_EXEMPT", cfg_text)
        cfg = distill.load(run)
        it, t = self.stage(run, cfg)
        rt = distill.find_runtime()
        name = distill.launch_trial(rt, cfg, run, 1, t, {"SECRET_TOKEN": secret}, "net-x",
                                    "http://127.0.0.1:3128", "img:tag")
        run_sh = (t / "run.sh").read_text()
        self.assertNotIn(secret, run_sh)
        self.assertNotIn("TRACK_EXEMPT", run_sh)
        self.assertIn("SECRET_TOKEN", run_sh)
        start = [c for c in self.calls() if c["argv"][:1] == ["run"]][-1]
        self.assertTrue(start["env_file_exists"])
        self.assertEqual("0o600", start["env_file_mode"])
        self.assertEqual("0o700", start["env_dir_mode"])
        self.assertEqual(["SECRET_TOKEN"], start["env_keys"])
        self.assertNotIn(secret, json.dumps(start["argv"]))
        env_file = Path(start["argv"][start["argv"].index("--env-file") + 1])
        self.assertFalse(env_file.exists())
        self.assertFalse(env_file.parent.exists())
        self.assertEqual(distill.container_name(run, 1, "t1"), name)
        for p in run.rglob("*"):
            if p.is_file():
                self.assertNotIn(secret, p.read_text(errors="replace"), p)

    def stage(self, run, cfg, n=1, k=1):
        it = distill.iter_dir(run, n)
        shutil.copytree(run / "skill", it / "skill")
        t = it / f"t{k}"
        t.mkdir(parents=True)
        distill.stage_trial(cfg, it, t, "prompt\n")
        return it, t


class QuotingTests(SecretTests):
    def test_model_id_with_command_substitution_stays_literal(self):
        model = "evil$(touch PWNED_A)`touch PWNED_B`'q\"x"
        run = self.init_run(model=model, env=())
        cfg = distill.load(run)
        self.assertEqual(model, cfg["model"])
        it, t = self.stage(run, cfg)
        rt = distill.find_runtime()
        cwd = os.getcwd()
        os.chdir(self.tmp)
        try:
            distill.launch_trial(rt, cfg, run, 1, t, {}, "net-x", "http://127.0.0.1:3128", "img:tag")
        finally:
            os.chdir(cwd)
        subprocess.run(["bash", "-n", str(t / "run.sh")], check=True)
        start = [c for c in self.calls() if c["argv"][:1] == ["run"]][-1]
        self.assertIn(f"MODEL={model}", start["argv"])
        for d in (self.tmp, t, run, Path(cwd)):
            self.assertFalse((d / "PWNED_A").exists())
            self.assertFalse((d / "PWNED_B").exists())
        last = (t / "run.sh").read_text().splitlines()[-1]
        self.assertEqual([str(self.stub), *start["argv"]], shlex.split(last)[1:])

    def test_student_args_are_separate_words(self):
        run = self.init_run(env=(), extra=("--student-args", "--thinking high --flag 'a b'"))
        cfg = distill.load(run)
        self.assertEqual(["--thinking", "high", "--flag", "a b"], cfg["student_args"])
        _, t = self.stage(run, cfg)
        self.assertEqual("--thinking\nhigh\n--flag\na b\n",
                         (t / "workspace" / ".distill" / "student-args").read_text())


class ProxyTests(Base):
    def start_proxy(self, allow):
        server = distill.ProxyServer("127.0.0.1", 0, allow, self.tmp / "proxy.log")
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def echo_server(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        self.addCleanup(srv.close)

        def serve():
            conn, _ = srv.accept()
            with conn:
                conn.sendall(conn.recv(1024).upper())
        threading.Thread(target=serve, daemon=True).start()
        return srv.getsockname()[1]

    def connect(self, port, target):
        s = socket.create_connection(("127.0.0.1", port), timeout=5)
        s.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
        return s, s.recv(1024).decode()

    def test_refuses_host_not_on_the_allowlist(self):
        port = self.start_proxy(["api.example.com"])
        s, reply = self.connect(port, "evil.example.net:443")
        s.close()
        self.assertTrue(reply.startswith("HTTP/1.1 403"), reply)
        s = socket.create_connection(("127.0.0.1", port), timeout=5)
        s.sendall(b"GET http://evil.example.net/x HTTP/1.1\r\nHost: evil.example.net\r\n\r\n")
        self.assertTrue(s.recv(1024).decode().startswith("HTTP/1.1 403"))
        s.close()
        log = (self.tmp / "proxy.log").read_text()
        self.assertIn("REFUSED CONNECT evil.example.net:443", log)
        self.assertIn("REFUSED GET evil.example.net:80", log)

    def test_passes_the_allowlisted_host(self):
        echo = self.echo_server()
        port = self.start_proxy([f"127.0.0.1:{echo}"])
        s, reply = self.connect(port, f"127.0.0.1:{echo}")
        self.assertTrue(reply.startswith("HTTP/1.1 200"), reply)
        s.sendall(b"hello")
        self.assertEqual(b"HELLO", s.recv(1024))
        s.close()
        s, reply = self.connect(port, f"127.0.0.1:{echo + 1 if echo < 65535 else echo - 1}")
        s.close()
        self.assertTrue(reply.startswith("HTTP/1.1 403"), reply)
        self.assertIn(f"ALLOWED CONNECT 127.0.0.1:{echo}", (self.tmp / "proxy.log").read_text())


class TimeoutTests(Base):
    def test_timeout_calls_stop_then_kill(self):
        os.environ["STUB_WAIT_SLEEP"] = "30"
        rt = distill.find_runtime()
        t0 = time.time()
        code, timed_out = distill.wait_container(rt, "sd-x-i01-t1", 1, self.tmp / "stdout.log")
        self.assertLess(time.time() - t0, 20)
        self.assertEqual((124, True), (code, timed_out))
        argvs = [c["argv"] for c in self.calls()]
        stop = argvs.index(["stop", "-t", "10", "sd-x-i01-t1"])
        kill = argvs.index(["kill", "sd-x-i01-t1"])
        self.assertLess(stop, kill)

    def test_wait_reports_timed_out(self):
        os.environ["STUB_WAIT_SLEEP"] = "30"
        rt = distill.find_runtime()
        t = self.tmp / "iters" / "01" / "t1"
        (t / "workspace" / ".distill" / "trace").mkdir(parents=True)
        distill.finish_trial(rt, t, "sd-x-i01-t1", 1)
        self.assertTrue((t / "timed_out").exists())
        self.assertEqual("timed out", distill.state(t))
        self.assertTrue(distill.done(t))

    def test_docker_release_opens_container_files_for_host(self):
        os.environ["SKILL_DISTILL_RUNTIME_KIND"] = "docker"
        rt = distill.find_runtime()
        t = self.tmp / "iters" / "01" / "t1"
        (t / "workspace" / ".distill" / "trace").mkdir(parents=True)
        distill.finish_trial(rt, t, "sd-x-i01-t1", 5, "img:tag")
        argvs = [c["argv"] for c in self.calls()]
        rm = argvs.index(["rm", "-f", "sd-x-i01-t1"])
        release = [i for i, a in enumerate(argvs) if a[:1] == ["run"] and "find" in a]
        self.assertEqual(1, len(release))
        a = argvs[release[0]]
        self.assertLess(rm, release[0])
        self.assertEqual(["--network", "none"], a[a.index("--network"):][:2])
        self.assertIn("--cap-drop=ALL", a)
        self.assertEqual(["img:tag", "find", "/x", "!", "-type", "l", "-user", "1000",
                          "-exec", "chmod", "a+rwX", "{}", "+"], a[a.index("img:tag"):])
        self.assertTrue(a[a.index("-v") + 1].endswith("/workspace:/x:rw"))

    def test_host_children_die_as_a_group(self):
        r = distill.run_group(["bash", "-c", "sleep 300 & echo $!; wait"], 1)
        self.assertEqual(124, r.returncode)
        child = int(r.stdout.split()[0])
        time.sleep(0.2)
        try:
            os.kill(child, 0)
            with open(f"/proc/{child}/stat") as f:
                alive = f.read().split()[2] != "Z"
        except (ProcessLookupError, FileNotFoundError):
            alive = False
        self.assertFalse(alive, "the background child outlived the timeout")


class RuntimeTests(Base):
    def test_no_runtime_on_path_refuses(self):
        os.environ.pop("SKILL_DISTILL_RUNTIME")
        empty = self.tmp / "emptybin"
        empty.mkdir()
        os.environ["PATH"] = str(empty)
        with self.assertRaises(SystemExit) as cm:
            distill.find_runtime()
        self.assertIn("no container runtime", str(cm.exception.code))

    def test_rootful_runtime_refuses(self):
        os.environ["STUB_ROOTLESS"] = "0"
        for kind in ("podman", "docker"):
            os.environ["SKILL_DISTILL_RUNTIME_KIND"] = kind
            with self.assertRaises(SystemExit):
                distill.find_runtime()

    def test_trial_refuses_more_than_four(self):
        run = self.init_run(env=())
        with self.assertRaises(SystemExit):
            distill.main(["trial", str(run), "-k", "5"])
        with self.assertRaises(SystemExit):
            distill.main(["init", str(self.tmp / "r2"), "--prompt", str(self.tmp / "prompt.md"),
                          "--student", "omp:m", "--base", "empty", "--trials", "5"])

    def test_defaults(self):
        self.assertEqual((2, 3, 30.0, 4), (distill.DEFAULT_TRIALS, distill.DEFAULT_ITERATIONS,
                                           distill.DEFAULT_TIMEOUT_MIN, distill.MAX_PARALLEL))
        run = self.init_run(env=())
        cfg = distill.load(run)
        self.assertEqual((2, 3, 30.0), (cfg["trials"], cfg["max_iters"], cfg["timeout_min"]))

    def test_slots_cap_parallel_trials_at_four(self):
        held = [distill.Slot(poll_s=0.05).__enter__() for _ in range(4)]
        got = threading.Event()

        def fifth():
            with distill.Slot(poll_s=0.05):
                got.set()
        th = threading.Thread(target=fifth, daemon=True)
        th.start()
        self.assertFalse(got.wait(0.5))
        held[0].__exit__(None, None, None)
        self.assertTrue(got.wait(5))
        for s in held[1:]:
            s.__exit__(None, None, None)


class HarnessTests(Base):
    def test_codex_student_is_refused(self):
        with self.assertRaises(SystemExit) as cm:
            distill.main(["init", str(self.tmp / "r"), "--prompt", __file__, "--student", "codex:gpt-x",
                          "--base", "empty"])
        self.assertIn("not supported", str(cm.exception.code))

    def test_adapters_exist_and_have_no_bypass_flags(self):
        self.assertEqual(("claude", "omp", "opencode"), distill.ADAPTER_NAMES)
        for name in distill.ADAPTER_NAMES:
            text = (SKILL / "adapters" / f"{name}.sh").read_text()
            code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
            for flag in ("--dangerously-skip-permissions", "--dangerously-bypass-approvals-and-sandbox",
                         "--auto-approve", "--yolo", "--auto ", "bypassPermissions"):
                self.assertNotIn(flag, code, f"{name}.sh carries {flag}")
            self.assertIn('SKILL_DISTILL_CONTAINER:-}" != 1', text)
        self.assertFalse((SKILL / "adapters" / "codex.sh").exists())

    def test_opencode_trace_parser(self):
        sys.path.insert(0, str(SKILL / "scripts"))
        import extract_session
        rows = [
            {"type": "step_start", "sessionID": "s", "part": {"type": "step-start"}},
            {"type": "tool_use", "sessionID": "s", "part": {"type": "tool", "tool": "write", "state": {
                "status": "completed", "input": {"filePath": "/work/hello.txt", "content": "hi"},
                "output": "Wrote file successfully."}}},
            {"type": "tool_use", "sessionID": "s", "part": {"type": "tool", "tool": "bash", "state": {
                "status": "error", "input": {"command": "false"}, "error": "exit 1"}}},
            {"type": "text", "sessionID": "s", "part": {"type": "text", "text": "DONE"}},
        ]
        log = self.tmp / "session.jsonl"
        log.write_text("".join(json.dumps(r) + "\n" for r in rows))
        s = extract_session.summarize(log)
        self.assertEqual("opencode", s["format"])
        self.assertEqual((2, 1), (s["tool_calls"], s["tool_errors"]))
        self.assertEqual(["/work/hello.txt"], s["files_written"])
        self.assertEqual("DONE", s["final"])


class FlagTests(SecretTests):
    """Design points 1 to 8, asserted on the argv the runtime receives."""

    def flags_of(self, argv):
        return argv

    def test_student_container_flags(self):
        run = self.init_run(env=("SECRET_TOKEN=x",))
        cfg = distill.load(run)
        _, t = self.stage(run, cfg)
        rt = distill.find_runtime()
        distill.launch_trial(rt, cfg, run, 1, t, {"SECRET_TOKEN": "x"}, "sd-net", "http://10.0.0.1:3128", "img:tag")
        argv = [c for c in self.calls() if c["argv"][:1] == ["run"]][-1]["argv"]
        self.assert_hardened(argv)
        self.assertEqual("sd-net", argv[argv.index("--network") + 1])
        vols = [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]
        # One mount only: /work. No host home, reference, checks.sh, acceptance.md or other trial.
        self.assertEqual([f"{(t / 'workspace').resolve()}:/work:rw,Z"], vols)
        self.assertNotIn("--mount", argv)
        self.assertNotIn("--volumes-from", argv)
        envs = [argv[i + 1] for i, a in enumerate(argv) if a == "-e"]
        self.assertIn("HTTPS_PROXY=http://10.0.0.1:3128", envs)
        self.assertIn("HTTP_PROXY=http://10.0.0.1:3128", envs)
        self.assertIn("HOME=/home", envs)
        self.assertIn("--env-file", argv)
        self.assertEqual(["img:tag", "bash", "/opt/skill-distill/adapters/omp.sh"], argv[-3:])

    def assert_hardened(self, argv):
        self.assertIn("--read-only", argv)
        tmpfs = [argv[i + 1] for i, a in enumerate(argv) if a == "--tmpfs"]
        self.assertTrue(any(x.startswith("/home:") for x in tmpfs))
        self.assertTrue(any(x.startswith("/tmp:") for x in tmpfs))
        self.assertEqual("1000:1000", argv[argv.index("--user") + 1])
        self.assertIn("--cap-drop=ALL", argv)
        self.assertEqual("no-new-privileges", argv[argv.index("--security-opt") + 1])
        for flag in ("--pids-limit", "--memory", "--cpus"):
            self.assertIn(flag, argv)
        self.assertIn("--userns=keep-id:uid=1000,gid=1000", argv)

    def test_supervise_creates_internal_network_and_cleans_up(self):
        run = self.init_run(env=("SECRET_TOKEN=x",))
        cfg = distill.load(run)
        it = distill.iter_dir(run, 1)
        shutil.copytree(run / "skill", it / "skill")
        for k in (1, 2):
            t = it / f"t{k}"
            t.mkdir(parents=True)
            distill.stage_trial(cfg, it, t, "prompt\n")
        os.environ["STUB_EXIT"] = "0"
        model = socket.socket()
        model.bind(("127.0.0.1", 0))
        model.listen()
        self.addCleanup(model.close)
        endpoint = f"127.0.0.1:{model.getsockname()[1]}"
        distill.supervise(run, 1, {"SECRET_TOKEN": "x"}, endpoint, rt=distill.find_runtime())
        argvs = [c["argv"] for c in self.calls()]
        net = f"sd-{distill.run_id(run)}-i01"
        self.assertIn(["network", "create", "--internal", net], argvs)
        self.assertIn(["network", "rm", net], argvs)
        unshare = [a for a in argvs if a[:2] == ["unshare", "--rootless-netns"]]
        self.assertEqual(1, len(unshare))
        self.assertEqual(["--allow", endpoint], unshare[0][unshare[0].index("--allow"):][:2])
        starts = [c for c in self.calls() if c["argv"][:1] == ["run"]]
        self.assertEqual(2, len(starts))
        for c in starts:
            self.assertTrue(c["env_file_exists"])
            p = Path(c["argv"][c["argv"].index("--env-file") + 1])
            self.assertFalse(p.exists())
            envs = [c["argv"][i + 1] for i, a in enumerate(c["argv"]) if a == "-e"]
            proxy = [e for e in envs if e.startswith("HTTPS_PROXY=")][0]
            self.assertRegex(proxy, r"^HTTPS_PROXY=http://127\.0\.0\.1:\d+$")
        for k in (1, 2):
            self.assertEqual("exit 0", distill.state(it / f"t{k}"))

    def test_docker_netns_prefers_rootlesskit_child(self):
        rt = distill.Runtime("docker", "docker")
        saved = os.environ.get("XDG_RUNTIME_DIR")
        with tempfile.TemporaryDirectory() as d:
            os.environ["XDG_RUNTIME_DIR"] = d
            try:
                Path(d, "docker.pid").write_text("111\n")
                self.assertEqual(["nsenter", "-U", "--preserve-credentials", "-n", "-t", "111"],
                                 distill.netns_prefix(rt))
                Path(d, "dockerd-rootless").mkdir()
                Path(d, "dockerd-rootless", "child_pid").write_text("222")
                self.assertEqual("222", distill.netns_prefix(rt)[-1])
            finally:
                if saved is None:
                    del os.environ["XDG_RUNTIME_DIR"]
                else:
                    os.environ["XDG_RUNTIME_DIR"] = saved

    def test_supervise_refuses_unreachable_endpoint_and_ends_trials(self):
        run = self.init_run(env=())
        cfg = distill.load(run)
        it = distill.iter_dir(run, 1)
        shutil.copytree(run / "skill", it / "skill")
        t = it / "t1"
        t.mkdir(parents=True)
        distill.stage_trial(cfg, it, t, "prompt\n")
        closed = socket.socket()
        closed.bind(("127.0.0.1", 0))
        port = closed.getsockname()[1]
        closed.close()
        with self.assertRaises(SystemExit) as cm:
            distill.supervise(run, 1, {}, f"127.0.0.1:{port}", rt=distill.find_runtime())
        self.assertIn("cannot reach the model endpoint", str(cm.exception))
        self.assertIn("169.254.1.2", str(cm.exception))
        argvs = [c["argv"] for c in self.calls()]
        self.assertFalse([a for a in argvs if a[:1] == ["run"]])
        self.assertIn(["network", "rm", f"sd-{distill.run_id(run)}-i01"], argvs)
        self.assertEqual("exit 125", distill.state(t))
        self.assertIn("cannot reach", (t / "error.txt").read_text())

    def test_evidence_container_flags(self):
        run = self.init_run(env=())
        cfg = distill.load(run)
        _, t = self.stage(run, cfg)
        (run / "checks.sh").write_text("exit 0\n")
        rt = distill.find_runtime()
        distill.collect(rt, run, t / "workspace", t / "evidence", run / "checks.sh", None, "t1")
        argv = [c for c in self.calls() if c["argv"][:1] == ["run"]][-1]["argv"]
        self.assert_hardened(argv)
        self.assertEqual("none", argv[argv.index("--network") + 1])
        self.assertNotIn("--env-file", argv)
        envs = [argv[i + 1] for i, a in enumerate(argv) if a == "-e"]
        self.assertFalse(any("PROXY" in e for e in envs))
        vols = [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]
        work = [v for v in vols if ":/work:" in v][0]
        self.assertNotEqual(str((t / "workspace").resolve()), work.split(":")[0])
        self.assertIn(f"{(run / 'checks.sh').resolve()}:/checks/checks.sh:ro,Z", vols)
        self.assertFalse((t / "evidence-work").exists())

    def test_safe_copy_skips_fifos_and_links_out(self):
        src = self.tmp / "student"
        (src / "d").mkdir(parents=True)
        (src / "d" / "f.txt").write_text("x")
        os.mkfifo(src / "pipe")
        os.symlink("/etc/passwd", src / "leak")
        dest = self.tmp / "copy"
        distill.safe_copy(src, dest, keep_symlinks=False)
        self.assertEqual("x", (dest / "d" / "f.txt").read_text())
        self.assertFalse((dest / "pipe").exists())
        self.assertFalse((dest / "leak").exists() or (dest / "leak").is_symlink())


if __name__ == "__main__":
    unittest.main()
