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
import time
import urllib.request
from pathlib import Path

from websockets.sync.client import connect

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


class Cdp:
    def __init__(self, ws_url: str):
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
