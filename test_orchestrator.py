"""Contract and end-to-end checks for the orchestrator service.

The rails and the phase bar read this API. When a shape changes, this fails
first, so the fix is one place.

    python3 test_orchestrator.py

The test starts a real service on a free port with fake agent commands, so it
needs no model key and no network. ORCH_PLAN_CMD and ORCH_WORK_CMD replace
agy and omp.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent


def check_parser():
    """A streamed harness run becomes one thinking line and one answer line.

    pi --mode json sends one line per fragment. Reading the whole line walks
    the repeated `partial` copy and repeats the reasoning, so this pins the
    delta path and the tool-call leak that came with it.
    """
    sys.path.insert(0, str(HERE))
    import orchestrator as o

    class Orch:
        def __init__(self):
            self.events = []

        def emit(self, kind, text, agent=0):
            self.events.append((kind, agent, text))

    lines = [
        json.dumps({"type": "agent_start"}),
        json.dumps({"type": "message_start", "message": {"role": "assistant"}}),
        json.dumps({"type": "message_update", "assistantMessageEvent": {
            "type": "thinking_delta", "delta": "Look at ",
            "partial": {"content": [{"type": "thinking", "thinking": "Look at "}]}}}),
        json.dumps({"type": "message_update", "assistantMessageEvent": {
            "type": "thinking_delta", "delta": "the file.",
            "partial": {"content": [{"type": "thinking",
                                     "thinking": "Look at the file."}]}}}),
        json.dumps({"type": "message_update", "assistantMessageEvent": {
            "type": "toolcall_delta", "delta": "{\"path\": \"a.py\"}"}}),
        json.dumps({"type": "message_end", "message": {"role": "assistant"}}),
        json.dumps({"type": "message_update", "assistantMessageEvent": {
            "type": "text_delta", "delta": "DONE"}}),
        json.dumps({"type": "message_end", "message": {"role": "assistant"}}),
    ]
    orch = Orch()
    parser = o._OutputParser()
    clean = []
    for line in lines:
        clean.extend(o._emit_output(orch, "agent", 0, parser.feed(line)))
    clean.extend(o._emit_output(orch, "agent", 0, parser.flush()))

    thinking = [t for k, _, t in orch.events if k == "thinking"]
    normal = [t for k, _, t in orch.events if k == "agent"]
    assert thinking == ["Look at the file."], thinking
    assert normal == ["DONE"], normal
    assert clean == ["DONE"], clean
    assert not any(t.strip().startswith("{") for _, _, t in orch.events), "json leaked"
    #An agy usage-only event must not print as raw json either.
    usage = json.dumps({"event": "step_update", "step_update": {
        "step_type": "agent_response", "usage": {"input_tokens": 10}}})
    assert parser.feed(usage) == [], "usage event printed"
    print("parser ok: one line per turn, no raw json")
sys.path.insert(0, str(HERE))

STATE = ("phase", "job", "plan", "agents", "last_event_id")
AGENT = ("index", "status", "model", "branch", "log_tail")
EVENT = ("event_id", "job_id", "phase", "kind", "agent", "text", "ts")
TASK = ("title", "brief")

PLAN = {
    "summary": "Two independent files",
    "tasks": [
        {"title": "Write a", "brief": "Create a.txt with the word a"},
        {"title": "Write b", "brief": "Create b.txt with the word b"},
    ],
    "verify": ["test -f a.txt", "test -f b.txt"],
}


def need(obj, keys, where):
    missing = set(keys) - set(obj)
    assert not missing, f"{where}: missing {sorted(missing)}"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.loads(r.read().decode())


def post(url, body):
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())


def get_raw(url):
    """A GET that returns (status, body) instead of raising on 4xx."""
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


def read_stream(base, after=0, want=1, limit=30.0):
    """Read SSE events until want events arrive or the time limit passes"""
    out, end = [], time.monotonic() + limit
    with urllib.request.urlopen(f"{base}/api/v1/stream?after_event_id={after}",
                                timeout=limit + 5) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if line.startswith("data:"):
                out.append(json.loads(line[5:].strip()))
                if len(out) >= want:
                    break
            if time.monotonic() > end:
                break
    return out


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True)


def make_repo() -> Path:
    repo = Path(tempfile.mkdtemp(prefix="orch-repo-"))
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.email", "t@t")
    git(repo, "config", "user.name", "t")
    (repo / "README.md").write_text("base\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "base")
    return repo


def make_fake_agents(bin_dir: Path, plan: dict):
    """Two small shell agents, no model needed"""
    planner = bin_dir / "plan.sh"
    planner.write_text("#!/bin/sh\ncat <<'EOF'\n" + json.dumps(plan) + "\nEOF\n")
    worker = bin_dir / "work.sh"
    #The brief is the last argument, so the file name comes from it
    worker.write_text(
        "#!/bin/sh\n"
        "echo working on: $*\n"
        "for f in a b; do\n"
        "  case \"$*\" in *\"$f.txt\"*) echo $f > $f.txt;; esac\n"
        "done\n"
        "echo done\n")
    for p in (planner, worker):
        p.chmod(0o755)
    return planner, worker


def duplicate_case():
    """A stray untracked copy of a branch file does not block the merge"""
    import orchestrator as svc

    repo = make_repo()
    git(repo, "checkout", "-q", "-b", "side")
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "side")
    git(repo, "checkout", "-q", "main")
    #Same content in the repo root, untracked
    (repo / "a.txt").write_text("a\n")
    ok, why = svc.merge_branch(repo, "side")
    assert ok, why
    assert git(repo, "ls-files", "a.txt").stdout.strip() == "a.txt", "a.txt untracked"
    shutil.rmtree(repo, ignore_errors=True)

    #A different copy is a real conflict and is left in place
    repo = make_repo()
    git(repo, "checkout", "-q", "-b", "side2")
    (repo / "b.txt").write_text("branch\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "side2")
    git(repo, "checkout", "-q", "main")
    (repo / "b.txt").write_text("mine\n")
    ok, why = svc.merge_branch(repo, "side2")
    assert not ok and "b.txt" in why, why
    assert (repo / "b.txt").read_text() == "mine\n", "user file was overwritten"
    shutil.rmtree(repo, ignore_errors=True)
    print("duplicate untracked ok")


def repair_case():
    """A branch that conflicts is re-run on the merged tree and lands"""
    import orchestrator as svc

    class Echo:
        """Stands in for the orchestrator: repair only emits and polls"""

        lock = threading.RLock()
        procs = {}

        def emit(self, *a):
            pass

        def stopped(self):
            return False

    repo = make_repo()
    (repo / "c.txt").write_text("base\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "c")
    git(repo, "checkout", "-q", "-b", "lunkagent/agent-0")
    (repo / "c.txt").write_text("agent\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "agent")
    git(repo, "checkout", "-q", "main")
    (repo / "c.txt").write_text("main\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "main")

    fixer = Path(repo).parent / "fix.sh"
    fixer.write_text("#!/bin/sh\nprintf 'merged\\n' > c.txt\n")
    fixer.chmod(0o755)
    old = (svc.WORK_CMD, list(svc.WORK_ARGS))
    svc.WORK_CMD, svc.WORK_ARGS = str(fixer), []
    try:
        ok, why = svc.merge_branch(repo, "lunkagent/agent-0")
        assert not ok, "the conflict should fail the first merge"
        ok, why = svc.repair_merge(Echo(), repo,
                                   {"index": 0, "title": "t"}, "fix c.txt")
        assert ok, why
    finally:
        svc.WORK_CMD, svc.WORK_ARGS = old
    assert (repo / "c.txt").read_text().strip() == "merged", "repair did not land"
    shutil.rmtree(repo, ignore_errors=True)
    print("conflict repair ok")


def wait_up(proc, base):
    """Poll until the service answers, or fail with its output."""
    for _ in range(100):
        try:
            return get(base + "/api/v1/state")
        except Exception:
            if proc.poll() is not None:
                raise AssertionError("service exited: " + proc.stdout.read())
            time.sleep(0.1)
    raise AssertionError("service did not start")


def steer_case():
    """A note typed during planning reaches the worker briefs"""
    bin_dir = Path(tempfile.mkdtemp(prefix="orch-bin-"))
    db = Path(tempfile.mkdtemp(prefix="orch-db-")) / "events.db"
    repo = make_repo()
    planner = bin_dir / "slow-plan.sh"
    #The pause is the point: it leaves a window to type a note
    planner.write_text("#!/bin/sh\nsleep 1.2\ncat <<'EOF'\n"
                       + json.dumps(PLAN) + "\nEOF\n")
    planner.chmod(0o755)
    _, worker = make_fake_agents(bin_dir, PLAN)
    port = free_port()
    env = dict(os.environ, ORCH_PORT=str(port), ORCH_BIND="127.0.0.1",
               ORCH_DB=str(db), ORCH_PLAN_CMD=str(planner),
               ORCH_WORK_CMD=str(worker), ORCH_MAX_AGENTS="4", NTFY_TOPIC="")
    proc = subprocess.Popen([sys.executable, str(HERE / "orchestrator.py")],
                            env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    base = f"http://127.0.0.1:{port}"
    try:
        wait_up(proc, base)
        res = post(base + "/api/v1/chat/send",
                   {"prompt": "make two files", "cwd": str(repo),
                    "session_id": "chatS"})
        assert res.get("ok") is True, res
        #Straight away, while the planner is still thinking
        got = post(base + "/api/v1/steer",
                   {"session_id": "chatS", "note": "use tabs not spaces"})
        assert got.get("ok") is True, got
        end = time.monotonic() + 60
        state = get(base + "/api/v1/state")
        while time.monotonic() < end and state["phase"] not in ("done", "failed"):
            time.sleep(0.2)
            state = get(base + "/api/v1/state")
        assert state["phase"] == "done", state
        tr = get(base + "/api/v1/job?session_id=chatS")
        lines = "\n".join(l for a in tr["agents"] for l in a["lines"])
        assert "use tabs not spaces" in lines, lines[:400]
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(repo, ignore_errors=True)
        shutil.rmtree(db.parent, ignore_errors=True)
        shutil.rmtree(bin_dir, ignore_errors=True)
    print("steer ok")


def tail_case():
    """The tail endpoint reads a long chat from disk, not through the WebUI.

    A five-megabyte session on disk is the case that made the phone crawl:
    the WebUI took seven seconds to answer, the file takes milliseconds."""
    session_dir = Path(tempfile.mkdtemp(prefix="orch-sess-")) / ".hermes" / "webui" / "sessions"
    session_dir.mkdir(parents=True)
    sid = "chatTail"
    rows = [{"role": "user" if i % 2 else "assistant", "content": "m%d " % i + "x" * 200}
            for i in range(900)]
    (session_dir / (sid + ".json")).write_text(json.dumps(
        {"session_id": sid, "title": "long chat", "model": "m", "messages": rows}))

    bin_dir = Path(tempfile.mkdtemp(prefix="orch-bin-"))
    db = Path(tempfile.mkdtemp(prefix="orch-db-")) / "events.db"
    planner, worker = make_fake_agents(bin_dir, PLAN)
    port = free_port()
    home = session_dir.parent.parent.parent
    env = dict(os.environ, ORCH_PORT=str(port), ORCH_BIND="127.0.0.1",
               ORCH_DB=str(db), ORCH_PLAN_CMD=str(planner),
               ORCH_WORK_CMD=str(worker), ORCH_MAX_AGENTS="4", NTFY_TOPIC="")
    #The service reads $HOME/.hermes/webui/sessions, so point HOME at the fixture
    env["HOME"] = str(home)
    proc = subprocess.Popen([sys.executable, str(HERE / "orchestrator.py")],
                            env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    base = f"http://127.0.0.1:{port}"
    try:
        wait_up(proc, base)
        started = time.monotonic()
        got = get(base + "/api/v1/messages?session_id=" + sid + "&limit=300")
        spent = time.monotonic() - started
        assert got["ok"], got
        session = got["session"]
        assert len(session["messages"]) == 300, len(session["messages"])
        assert session["total_messages"] == 900, session["total_messages"]
        assert session["truncated"] is True
        assert session["messages"][-1]["content"].startswith("m899 "), session["messages"][-1]
        assert session["title"] == "long chat", session
        #The 900-row file is under 200 KB, so a slow answer means the WebUI path ran
        assert spent < 1.0, "tail took %.2fs, so it did not read the file" % spent
        #A path-shaped id must not escape the session directory
        bad = get_raw(base + "/api/v1/messages?session_id=../../etc/passwd")
        assert bad[0] != 200, bad
        assert get_raw(base + "/api/v1/messages")[0] == 400, "missing session_id"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(session_dir.parent.parent.parent, ignore_errors=True)
        shutil.rmtree(bin_dir, ignore_errors=True)
        shutil.rmtree(db.parent, ignore_errors=True)
    print("message tail ok")


def check_update():
    """The Update button pulls a clean checkout and refuses a dirty one.

    A dirty tree means an agent, or the user, has work in place; a pull there
    could overwrite it, so the answer is 409 and no change on disk.
    """
    sys.path.insert(0, str(HERE))
    import orchestrator as orch
    root = Path(tempfile.mkdtemp(prefix="orch-upd-"))
    origin = root / "origin.git"
    work = root / "work"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True)
    (work / "a.txt").write_text("a", encoding="utf-8")
    for args in (["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "a"],
                 ["push", "-q", "-u", "origin", "HEAD"]):
        subprocess.run(["git", "-C", str(work), *args], check=True)
    (work / "b.txt").write_text("b", encoding="utf-8")
    out, code = orch.run_update(work)
    assert code == 409 and not out["ok"], (code, out)
    (work / "b.txt").unlink()
    out, code = orch.run_update(work)
    assert code == 200 and out["ok"], (code, out)
    shutil.rmtree(root, ignore_errors=True)
    print("update ok: dirty tree refused, clean tree pulled")


def run():
    check_parser()
    check_update()
    duplicate_case()
    repair_case()
    steer_case()
    tail_case()
    bin_dir = Path(tempfile.mkdtemp(prefix="orch-bin-"))
    db = Path(tempfile.mkdtemp(prefix="orch-db-")) / "events.db"
    repo = make_repo()
    planner, worker = make_fake_agents(bin_dir, PLAN)
    port = free_port()
    env = dict(os.environ,
               ORCH_PORT=str(port),
               ORCH_BIND="127.0.0.1",
               ORCH_DB=str(db),
               ORCH_PLAN_CMD=str(planner),
               ORCH_WORK_CMD=str(worker),
               ORCH_MAX_AGENTS="4",
               NTFY_TOPIC="")
    proc = subprocess.Popen([sys.executable, str(HERE / "orchestrator.py")],
                            env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    base = f"http://127.0.0.1:{port}"
    try:
        state = wait_up(proc, base)

        need(state, STATE, "state")
        assert state["phase"] == "idle", state["phase"]
        assert state["agents"] == [], state["agents"]

        #The shells run on their own origin, so every reply carries CORS
        with urllib.request.urlopen(base + "/api/v1/state", timeout=5) as r:
            assert r.headers.get("Access-Control-Allow-Origin") == "*", "no CORS header"

        #A stale cursor replays nothing and does not block
        assert read_stream(base, after=10**9, want=1, limit=1.0) == []

        res = post(base + "/api/v1/chat/send",
                   {"prompt": "make two files", "mode": "smart",
                    "cwd": str(repo), "session_id": "chatA"})
        assert res.get("ok") is True, res
        job_id = res["job_id"]

        #Wait for the pipeline to finish
        end = time.monotonic() + 60
        while time.monotonic() < end:
            state = get(base + "/api/v1/state")
            if state["phase"] in ("done", "failed"):
                break
            time.sleep(0.2)
        assert state["phase"] == "done", f"phase {state['phase']}"
        assert state["job"]["id"] == job_id

        #Plan came back in the contract shape
        need(state["plan"], ("summary", "tasks"), "plan")
        assert len(state["plan"]["tasks"]) == 2, state["plan"]
        need(state["plan"]["tasks"][0], TASK, "plan.tasks[0]")

        #Both workers ran and merged
        assert len(state["agents"]) == 2, state["agents"]
        for agent in state["agents"]:
            need(agent, AGENT, "agents[]")
            assert agent["status"] == "done", agent
        assert (repo / "a.txt").exists(), "a.txt did not merge"
        assert (repo / "b.txt").exists(), "b.txt did not merge"

        #Event log is ordered, replayable, and carries the phases
        events = read_stream(base, after=0, want=10_000, limit=3.0)
        assert events, "no events"
        for ev in events:
            need(ev, EVENT, "events[]")
        ids = [e["event_id"] for e in events]
        assert ids == sorted(ids), "event ids are not monotonic"
        assert len(ids) == len(set(ids)), "duplicate event ids"
        phases = {e["phase"] for e in events}
        for want_phase in ("orchestrator", "worker", "validator"):
            assert want_phase in phases, f"no {want_phase} event"
        assert state["last_event_id"] == max(ids), "last_event_id is stale"

        #A chat only sees its own job; a chat with no job stays idle
        mine = get(base + "/api/v1/state?session_id=chatA")
        assert mine["phase"] == "done" and len(mine["agents"]) == 2, mine
        other = get(base + "/api/v1/state?session_id=chatB")
        assert other["phase"] == "idle" and other["agents"] == [], other

        #The transcript carries the prompt, the planner output and each agent
        tr = get(base + "/api/v1/job?session_id=chatA")
        assert tr["ok"] and tr["job"]["prompt"] == "make two files", tr
        assert tr["planner"], "no planner output"
        assert tr["agents"][0]["title"], "agent has no title"
        assert tr["agents"][0]["lines"], "agent has no log"

        #A cursor in the middle replays only the tail
        tail = read_stream(base, after=ids[len(ids) // 2], want=1, limit=3.0)
        assert tail and tail[0]["event_id"] > ids[len(ids) // 2]

        #A restart keeps the rails: the snapshot is on disk
        proc.terminate()
        proc.wait(timeout=10)
        proc = subprocess.Popen([sys.executable, str(HERE / "orchestrator.py")],
                                env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)
        wait_up(proc, base)
        kept = get(base + "/api/v1/state?session_id=chatA")
        assert kept["job"] and kept["job"]["id"] == job_id, kept
        assert kept["phase"] == "done" and len(kept["agents"]) == 2, kept
        assert get(base + "/api/v1/state?session_id=chatB")["phase"] == "idle"
        assert (repo / "a.txt").read_text().strip() == "a", "worker output lost"

        #Stop on an idle service is a no-op, not an error
        assert post(base + "/api/v1/stop", {}).get("ok") is True

        #A second job replaces the first without a restart
        res2 = post(base + "/api/v1/chat/send",
                    {"prompt": "again", "mode": "smart", "cwd": str(repo)})
        assert res2["job_id"] != job_id, "job id reused"

        #The repo listing and one file read, path-guarded
        files = get(base + "/api/v1/files?cwd=" + str(repo))
        assert files["ok"] and "a.txt" in files["files"], files
        one = get(base + "/api/v1/files/read?cwd=" + str(repo) + "&path=a.txt")
        assert one["ok"] and one["text"].strip() == "a", one
        out = get_raw(base + "/api/v1/files/read?cwd=" + str(repo)
                      + "&path=../../etc/passwd")
        assert out[0] == 400 and "outside" in out[1].get("reason", ""), out
        print("orchestrator ok: 2 agents, merged, %d events" % len(events))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(bin_dir, ignore_errors=True)
        shutil.rmtree(db.parent, ignore_errors=True)
        shutil.rmtree(repo, ignore_errors=True)


if __name__ == "__main__":
    run()
