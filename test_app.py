"""End to end check of the built app in headless Chromium.

Starts the preview server, opens the app with a known server in the URL,
reads the DOM, sends one direct prompt, and waits for the reply.

    python3 test_app.py

Needs chromium, node_modules and a reachable Hermes host. WebUI CORS must
allow the app origin, or the browser needs --disable-web-security.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOST = os.environ.get("LUNKAGENT_SERVER", "")
CWD = os.environ.get("LUNKAGENT_CWD", str(HERE))
PROFILE = Path.home() / ".cache" / "lunkagent-cdp"
PORT = 9333


def free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def default_host() -> str:
    """127.0.0.1, unless the service only listens on another address."""
    if not free(8788):
        return "http://127.0.0.1:8788"
    home = Path.home()
    for path in (home / ".config" / "systemd" / "user"
                 / "lunkagent-orchestrator.service",
                 home / ".config" / "lunkagent" / "env"):
        try:
            text = path.read_text()
        except OSError:
            continue
        for line in text.splitlines():
            if "ORCH_BIND=" in line:
                bind = line.split("ORCH_BIND=", 1)[1].strip().strip('"')
                if bind and bind != "0.0.0.0":
                    return f"http://{bind}:8788"
    return "http://127.0.0.1:8788"


def pick_port() -> int:
    for port in (5273, 5274, 5275, 5276):
        if free(port):
            return port
    raise SystemExit("no free app port in 5273-5276")


def wait_http(url: str, limit: float = 30.0) -> None:
    end = time.monotonic() + limit
    while time.monotonic() < end:
        try:
            urllib.request.urlopen(url, timeout=1)
            return
        except Exception:
            time.sleep(0.2)
    raise AssertionError(f"no answer from {url}")


def new_session(cwd: str) -> str:
    """A throwaway session, so the check never writes into a live chat."""
    body = json.dumps({"workspace": cwd}).encode()
    req = urllib.request.Request(
        f"{HOST}/webui/api/session/new", data=body,
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.loads(r.read().decode())
    return data.get("session_id") or data["session"]["session_id"]


CELL_COUNT = 13
TERMINAL = ("done", "failed")


def cell_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def cell_get(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.loads(r.read().decode())


def cell_post(url, body):
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())


def cell_git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True)


def cell_wait(proc, base, limit=20.0):
    """Wait for the throwaway service, keeping its output when it dies."""
    end = time.monotonic() + limit
    while time.monotonic() < end:
        try:
            return cell_get(base + "/api/v1/state")
        except Exception:
            if proc.poll() is not None:
                raise AssertionError("service exited: " + proc.stdout.read())
            time.sleep(0.1)
    raise AssertionError("service did not start")


def cell_agents(bin_dir: Path):
    """A planner with thirteen cells and a worker with mixed outcomes."""
    plan = {
        "summary": "Thirteen cells finish without a 10/13 stall",
        "tasks": [
            {"title": f"Cell {i:02d}",
             "brief": f"CELL {i:02d}: write cell_{i:02d}.txt"}
            for i in range(CELL_COUNT)
        ],
        "verify": [],
    }
    planner = bin_dir / "plan-cells.sh"
    planner.write_text("#!/bin/sh\ncat <<'EOF'\n"
                       + json.dumps(plan) + "\nEOF\n")

    worker = bin_dir / "work-cells.sh"
    script = ["#!/bin/sh", 'prompt="$*"', 'case "$prompt" in']
    #Finish ten at different speeds, then fail, no-op, and succeed. A stall
    #at ten of thirteen leaves the last three running forever.
    for i in range(10):
        script.append(
            f'  *"CELL {i:02d}"*) sleep {0.03 + i * 0.03:.2f}; '
            f"printf '{i}\\n' > cell_{i:02d}.txt ;;")
    script += [
        '  *"CELL 10"*) sleep 1.10; echo "cell 10 failed on purpose" >&2; exit 7 ;;',
        '  *"CELL 11"*) sleep 1.30; echo "cell 11 finished with no changes" ;;',
        '  *"CELL 12"*) sleep 1.50; printf "12\\n" > cell_12.txt ;;',
        '  *) echo "unknown cell" >&2; exit 9 ;;',
        "esac",
        "echo done",
    ]
    worker.write_text("\n".join(script) + "\n")
    for path in (planner, worker):
        path.chmod(0o755)
    return planner, worker


def thirteen_cells_case() -> None:
    """13/13 cells must be terminal; a run that stops at 10/13 fails."""
    bin_dir = Path(tempfile.mkdtemp(prefix="app-cells-bin-"))
    db = Path(tempfile.mkdtemp(prefix="app-cells-db-")) / "events.db"
    repo = Path(tempfile.mkdtemp(prefix="app-cells-repo-"))
    cell_git(repo, "init", "-b", "main")
    cell_git(repo, "config", "user.email", "t@t")
    cell_git(repo, "config", "user.name", "t")
    (repo / "README.md").write_text("base\n")
    cell_git(repo, "add", "-A")
    cell_git(repo, "commit", "-m", "base")
    planner, worker = cell_agents(bin_dir)
    port = cell_port()
    env = dict(os.environ, ORCH_PORT=str(port), ORCH_BIND="127.0.0.1",
               ORCH_DB=str(db), ORCH_PLAN_CMD=str(planner),
               ORCH_PLAN_ARGS="", ORCH_WORK_CMD=str(worker),
               ORCH_WORK_ARGS="", ORCH_MAX_AGENTS=str(CELL_COUNT),
               NTFY_TOPIC="")
    proc = subprocess.Popen([sys.executable, str(HERE / "orchestrator.py")],
                            env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    base = f"http://127.0.0.1:{port}"
    try:
        cell_wait(proc, base)
        res = cell_post(base + "/api/v1/chat/send",
                        {"prompt": "run thirteen cells", "mode": "smart",
                         "cwd": str(repo), "session_id": "cells"})
        assert res.get("ok") is True, res

        #Record progress so a run that reaches 10/13 and stops is diagnosable.
        seen, state, terminal = set(), {}, 0
        end = time.monotonic() + 90
        while time.monotonic() < end:
            state = cell_get(base + "/api/v1/state?session_id=cells")
            agents = state.get("agents") or []
            terminal = sum(a.get("status") in TERMINAL for a in agents)
            seen.add((terminal, len(agents)))
            if state.get("phase") in TERMINAL:
                break
            time.sleep(0.05)
        agents = state.get("agents") or []
        terminal = sum(a.get("status") in TERMINAL for a in agents)
        if state.get("phase") not in TERMINAL:
            raise AssertionError(
                f"execution stalled at {terminal}/{CELL_COUNT} cells: "
                f"phase={state.get('phase')} seen={sorted(seen)}")

        assert len(agents) == CELL_COUNT, agents
        #A stall leaves three running at 10/13; success is 13/13 terminal.
        assert terminal == CELL_COUNT, (terminal, sorted(seen))
        assert all(a.get("status") in TERMINAL for a in agents), agents
        assert max((done for done, total in seen if total == CELL_COUNT),
                   default=0) == CELL_COUNT, sorted(seen)
        assert any(done > 10 for done, total in seen
                   if total == CELL_COUNT), sorted(seen)
        assert [a.get("status") for a in agents].count("done") == 12, agents
        assert [a.get("status") for a in agents].count("failed") == 1, agents
        assert state.get("phase") == "failed", state.get("phase")

        #The failed and no-op cells are terminal without producing files, and
        #the slow cell after the failure still landed.
        assert not (repo / "cell_10.txt").exists(), "failed cell wrote output"
        assert not (repo / "cell_11.txt").exists(), "no-op cell wrote output"
        assert (repo / "cell_12.txt").read_text().strip() == "12"
        for i in range(10):
            assert (repo / f"cell_{i:02d}.txt").exists(), f"cell {i} not merged"

        transcript = cell_get(base + "/api/v1/job?session_id=cells")
        assert transcript["ok"], transcript
        assert len(transcript["agents"]) == CELL_COUNT, transcript["agents"]
        assert all(a.get("status") in TERMINAL for a in transcript["agents"])
        print("cells ok: 13/13 terminal, advanced past 10/13")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(bin_dir, ignore_errors=True)
        shutil.rmtree(db.parent, ignore_errors=True)
        shutil.rmtree(repo, ignore_errors=True)


def test_thirteen_cells() -> None:
    """Pytest entry point: 13 cells must not stall at 10/13."""
    thirteen_cells_case()


class Cdp:
    def __init__(self, ws_url: str):
        from websockets.sync.client import connect
        self.ws = connect(ws_url, max_size=None)
        self.n = 0

    def call(self, method: str, **params):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self.n:
                if "error" in msg:
                    raise AssertionError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    def js(self, expr: str):
        out = self.call(
            "Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        return out.get("result", {}).get("value")

    def until(self, expr: str, limit: float = 30.0):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            value = self.js(expr)
            if value:
                return value
            time.sleep(0.3)
        raise AssertionError(f"timeout waiting for {expr}")


def main() -> None:
    thirteen_cells_case()
    global HOST
    HOST = HOST or default_host()
    if not (HERE / "dist" / "index.html").is_file():
        raise SystemExit("run npm run build first")
    app_port = pick_port()

    server = subprocess.Popen(
        ["npx", "vite", "preview", "--port", str(app_port), "--strictPort",
         "--host", "127.0.0.1"],
        cwd=HERE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True)
    shutil.rmtree(PROFILE, ignore_errors=True)
    chrome = shutil.which("chromium") or shutil.which("chromium-browser")
    if not chrome:
        raise SystemExit("no chromium on PATH")
    browser = subprocess.Popen(
        [chrome, "--headless=new", "--no-sandbox", "--disable-gpu",
         *(["--disable-web-security"] if os.environ.get("LUNKAGENT_INSECURE") else []),
         f"--user-data-dir={PROFILE}",
         f"--remote-debugging-port={PORT}", "--window-size=1400,900",
         "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    try:
        wait_http(f"http://127.0.0.1:{app_port}/")
        wait_http(f"http://127.0.0.1:{PORT}/json/version")
        pages = json.loads(urllib.request.urlopen(
            f"http://127.0.0.1:{PORT}/json/list", timeout=5).read())
        page = next(p for p in pages if p["type"] == "page")
        cdp = Cdp(page["webSocketDebuggerUrl"])
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")

        url = f"http://127.0.0.1:{app_port}/?server={HOST}&cwd={CWD}"
        #Setup asks for one thing only: a bad path used to answer 400 here
        cdp.call("Page.navigate", url=f"http://127.0.0.1:{app_port}/")
        cdp.until("document.body && document.body.innerText")
        cdp.js("localStorage.clear()")
        cdp.call("Page.navigate", url=f"http://127.0.0.1:{app_port}/")
        cdp.until("document.body.innerText.includes('SERVICE ADDRESS')")
        assert cdp.js("document.querySelectorAll('input').length") == 1, "extra setup field"
        assert "Project folder" not in cdp.js("document.body.innerText")
        print("setup ok: address only")
        #Seed the throwaway session on the app origin, then load it
        sid = new_session(CWD)
        cdp.js("localStorage.setItem('lunkagent.session', %s)" % json.dumps(sid))
        cdp.call("Page.navigate", url=url)
        body = cdp.until("document.body && document.body.innerText.length > 0"
                         " && document.body.innerText")
        assert "New chat" in body or "IDLE" in body, body[:400]
        #Both rails are part of the layout, not something to go looking for
        assert cdp.js("document.querySelectorAll('aside').length") == 2, "rails missing"
        assert "PLANNER" in body.upper() and "CODERS" in body.upper(), body[:400]
        assert cdp.js("!!document.querySelector('button[title=\"Menu\"]')"), "no menu"
        assert cdp.js("!!document.querySelector('button[title=\"API usage\"]')"), "no robot"
        print("shell ok: header, menu, robot, two rails")

        #A stored WebUI address (8787) 404s on every call; it is repaired on load
        webui_host = HOST.replace(":8788", ":8787")
        assert webui_host != HOST, HOST
        stale = {"server": webui_host, "cwd": CWD, "limits": {}}
        cdp.js("localStorage.setItem('lunkagent.config', %s)" % json.dumps(json.dumps(stale)))
        cdp.call("Page.navigate", url=f"http://127.0.0.1:{app_port}/")
        cdp.until("document.body && document.body.innerText.length > 0")
        cdp.until("!!document.querySelector('button[title=\"Switch chat\"],"
                  " button[title=\"New chat\"]')")
        cdp.js("document.querySelector('button[title=\"Switch chat\"],"
               " button[title=\"New chat\"]').click()")
        listed = cdp.until("(() => { const n = [...document.querySelectorAll('button')]"
                           ".filter(b => b.title && b.title !== 'Menu'"
                           " && b.title !== 'API usage').length; return n > 2 ? n : false; })()")
        print("webui port repair ok: picker lists", listed, "chats")

        #New chat must actually open a fresh session, not silently do nothing
        cdp.js("[...document.querySelectorAll('button')]"
               ".filter(b=>b.innerText.trim()==='New chat').pop().click()")
        made = cdp.until("(() => { const v = localStorage.getItem('lunkagent.session');"
                         " return v && v !== %s ? v : false; })()" % json.dumps(sid))

        assert made and made != sid, (made, sid)
        print("new chat ok:", made)

        #The menu toggles a rail away and back
        cdp.js("document.querySelector('button[title=\"Menu\"]').click()")
        cdp.until("[...document.querySelectorAll('button')].some(b=>b.innerText.trim()==='Coders')")
        cdp.js("[...document.querySelectorAll('button')].find(b=>b.innerText.trim()==='Coders').click()")
        cdp.until("document.querySelectorAll('aside').length === 1")
        print("rails ok: menu hides the coder panel")

        #Rails fill from the pipeline state
        cdp.until("document.body.innerText.toUpperCase().includes('IDLE')")
        print("state ok: idle phase painted")
        print("tail:", (cdp.js("document.body.innerText") or "")[-160:].replace("\n", " | "))

        #Close it again so the chat is unobstructed
        cdp.js("(() => { const b=[...document.querySelectorAll('button')]"
               ".find(b=>b.title==='Close'); if (b) b.click(); return true; })()")

        #One direct prompt goes to the WebUI and streams back
        cdp.js("window.__errs=[];addEventListener('unhandledrejection',"
               "e=>window.__errs.push(String(e.reason)));"
               "addEventListener('error',e=>window.__errs.push(String(e.message)))")
        cdp.js("""(() => {
          const ta = document.querySelector('textarea');
          const set = Object.getOwnPropertyDescriptor(
            HTMLTextAreaElement.prototype, 'value').set;
          set.call(ta, 'Reply with only the word pong');
          ta.dispatchEvent(new Event('input', { bubbles: true }));
          const btn = [...document.querySelectorAll('button')]
            .find(b => b.title === 'Send');
          btn.click();
          return true;
        })()""")
        try:
            reply = cdp.until(
                "(() => { const t = document.body.innerText;"
                " return /pong/i.test(t.replace(/Reply with only the word pong/i,'')) && t; })()",
                limit=120)
        except AssertionError:
            print("ERR:", cdp.js("window.__errs"))
            print("TAIL:", (cdp.js("document.body.innerText") or "")[-400:].replace("\n", " | "))
            raise
        assert "pong" in reply.lower(), reply[-500:]
        print("chat ok: prompt sent and answer streamed")

        #Let the stream close, then the transcript must hold both turns
        cdp.until("[...document.querySelectorAll('button')].some(b=>b.title==='Send')", limit=60)
        settled = cdp.until("document.body.innerText.includes('Reply with only the word pong')"
                            " && document.body.innerText", limit=30)
        assert "pong" in settled.lower(), settled[-300:]
        print("settle ok: both turns in the transcript")

        shot = cdp.call("Page.captureScreenshot", format="png")
        import base64
        (HERE / "docs" / "app.png").write_bytes(base64.b64decode(shot["data"]))
        print("screenshot: docs/app.png")
    finally:
        browser.terminate()
        for p in (browser, server):
            try:
                if p is server:
                    os.killpg(os.getpgid(p.pid), 15)
                p.wait(timeout=5)
            except (subprocess.TimeoutExpired, ProcessLookupError):
                p.kill()


if __name__ == "__main__":
    main()
