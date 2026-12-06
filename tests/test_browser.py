"""Offline tests for antigravity-plus/skills/browser/scripts/browser.py.

Uses a pure-Python RFC 6455 WebSocket client as a fake Chrome extension and an isolated temp HOME.
Covers WS handshake/framing (masking, fragmentation, >=1 MB frame, ping/pong/close), pairing
(valid, one-time, TTL expiry, 5-try 429 rate limit, re-pair same browser_id), bad Origin/token/hello,
local/remote detection, browser selection rules, localhost rewrite for remote (+ closed port error +
--force), /api/* loopback & token auth, full api/call round-trip, timeout, detached hub start/status/
stop/ensure, CLI header formatting, screenshot saving to shots/, and zero leftover hub processes.
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
import io

PLUGIN, SP = sys.argv[1], sys.argv[2]
SCRIPT = os.path.join(PLUGIN, "skills", "browser", "scripts", "browser.py")
HOOKS = os.path.join(PLUGIN, "hooks")
HOME = os.path.expanduser("~")
BROWSER_DIR = os.path.join(HOME, ".gemini", "antigravity-plus", "browser")
SHOTS_DIR = os.path.join(BROWSER_DIR, "shots")

sys.path.insert(0, os.path.dirname(SCRIPT))
sys.path.insert(0, HOOKS)
import browser as B  # noqa: E402
import compat  # noqa: E402

ok = True


def check(name: str, cond: bool, detail: object = "") -> None:
    global ok
    ok &= bool(cond)
    print(f"{'✅' if cond else '❌'} {name}" + ("" if cond else f" → {str(detail)[:900]}"))


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        r = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return str(pid) in (r.stdout or "")
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def http_req(
    port: int,
    method: str,
    path: str,
    body: object = None,
    headers: dict | None = None,
    timeout: float = 5.0,
) -> tuple[int, dict, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        hdrs = dict(headers or {})
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, dict(resp.getheaders()), data
    finally:
        conn.close()


class _SockReader:
    """Simple buffered reader over a raw socket that survives socket timeouts."""

    def __init__(self, sock: socket.socket, initial: bytes = b"") -> None:
        self.sock = sock
        self.buf = bytearray(initial)

    def read(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self.buf)))
            if not chunk:
                break
            self.buf.extend(chunk)
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out


class FakeWSClient:
    """Minimal RFC 6455 WebSocket client for testing the hub."""

    def __init__(self, sock: socket.socket, leftover: bytes = b"") -> None:
        self.sock = sock
        self.rfile = _SockReader(sock, leftover)
        self.closed = False

    @classmethod
    def connect(
        cls,
        port: int,
        origin: str | None = "chrome-extension://abcdefghijklmnop",
        extra_headers: dict | None = None,
        timeout: float = 5.0,
    ) -> tuple[int, dict, bytes, "FakeWSClient | None"]:
        sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        lines = [
            "GET /ext HTTP/1.1",
            f"Host: 127.0.0.1:{port}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {key}",
            "Sec-WebSocket-Version: 13",
        ]
        if origin is not None:
            lines.append(f"Origin: {origin}")
        for k, v in (extra_headers or {}).items():
            lines.append(f"{k}: {v}")
        req = ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")
        sock.sendall(req)

        raw = bytearray()
        while b"\r\n\r\n" not in raw:
            chunk = sock.recv(4096)
            if not chunk:
                break
            raw.extend(chunk)
        head, _, rest = bytes(raw).partition(b"\r\n\r\n")
        head_lines = head.decode("iso-8859-1", errors="replace").split("\r\n")
        status_line = head_lines[0] if head_lines else ""
        parts = status_line.split(" ", 2)
        status = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
        resp_hdrs: dict[str, str] = {}
        for line in head_lines[1:]:
            k, _, v = line.partition(":")
            if k:
                resp_hdrs[k.strip().lower()] = v.strip()

        if status != 101:
            cl = int(resp_hdrs.get("content-length") or "0")
            body = bytearray(rest)
            while len(body) < cl:
                chunk = sock.recv(cl - len(body))
                if not chunk:
                    break
                body.extend(chunk)
            sock.close()
            return status, resp_hdrs, bytes(body), None

        expected = base64.b64encode(hashlib.sha1((key + B.WS_GUID).encode("ascii")).digest()).decode("ascii")
        if resp_hdrs.get("sec-websocket-accept") != expected:
            sock.close()
            raise AssertionError(f"Bad Sec-WebSocket-Accept: {resp_hdrs.get('sec-websocket-accept')} != {expected}")

        return status, resp_hdrs, b"", cls(sock, rest)

    def send_frame(self, opcode: int, payload: bytes, mask: bool = True, fin: bool = True) -> None:
        self.sock.sendall(B.ws_encode_frame(opcode, payload, mask=mask, fin=fin))

    def send_json(self, obj: dict) -> None:
        self.send_frame(0x1, json.dumps(obj).encode("utf-8"), mask=True, fin=True)

    def recv_frame(self, timeout: float = 5.0) -> tuple[bool, int, bytes]:
        self.sock.settimeout(timeout)
        return B.ws_read_frame(self.rfile, require_mask=False, max_size=B.MAX_WS_FRAME)

    def recv_json(self, timeout: float = 5.0) -> dict | None:
        while True:
            try:
                fin, op, payload = self.recv_frame(timeout=timeout)
            except (EOFError, OSError):
                return None
            if op == 0x8:
                return None
            if op == 0x9:
                self.send_frame(0xA, payload, mask=True)
                continue
            if op == 0xA:
                continue
            if op == 0x1 and fin:
                return json.loads(payload.decode("utf-8"))

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            try:
                self.send_frame(0x8, struct.pack("!H", 1000), mask=True)
            except OSError:
                pass
            try:
                self.sock.close()
            except OSError:
                pass


class FakeExtension:
    """Background fake Chrome extension that speaks the hub WS protocol."""

    def __init__(
        self,
        port: int,
        token: str,
        browser_id: str,
        name: str,
        handler,
        extra_headers: dict | None = None,
        ua: str = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) Chrome/142.0.0.0",
        platform: str = "macOS",
    ) -> None:
        self.port = port
        self.token = token
        self.browser_id = browser_id
        self.name = name
        self.handler = handler
        self.extra_headers = extra_headers or {}
        self.ua = ua
        self.platform = platform
        self.welcome: dict | None = None
        self.received_cmds: list[dict] = []
        self.hub_states: list[dict] = []
        self.chat_msgs: list[dict] = []
        self.ws: FakeWSClient | None = None
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> dict | None:
        self._thread.start()
        self._ready.wait(timeout=5.0)
        return self.welcome

    def _run(self) -> None:
        try:
            st, _, _, ws = FakeWSClient.connect(self.port, extra_headers=self.extra_headers)
            if st != 101 or ws is None:
                return
            self.ws = ws
            ws.send_json({
                "type": "hello",
                "token": self.token,
                "browser_id": self.browser_id,
                "name": self.name,
                "ua": self.ua,
                "platform": self.platform,
                "version": "142",
            })
            self.welcome = ws.recv_json(timeout=5.0)
            if not self.welcome or self.welcome.get("type") != "welcome":
                return
            ws.send_json({"type": "state", "allowed": True, "all_tabs": False, "allow_js": False, "name": self.name})
        finally:
            self._ready.set()

        assert self.ws is not None
        while not self._stop.is_set():
            msg = self.ws.recv_json(timeout=0.3)
            if msg is None:
                if self.ws.closed:
                    break
                continue
            if msg.get("type") == "cmd":
                self.received_cmds.append(msg)
                reply = self.handler(msg)
                if reply is not None:
                    self.ws.send_json(reply)
            elif msg.get("type") == "hub_state":
                self.hub_states.append(msg)
            elif msg.get("type") in ("chat_meta", "chat_event", "chat_threads", "chat_history"):
                self.chat_msgs.append(msg)

    def stop(self) -> None:
        self._stop.set()
        if self.ws is not None:
            self.ws.close()
        self._thread.join(timeout=2.0)


def run_cli(*args: str, env: dict | None = None, timeout: float = 20.0) -> tuple[int, str, str]:
    e = dict(os.environ)
    if env:
        e.update(env)
    r = subprocess.run(
        [sys.executable, SCRIPT, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=e,
        timeout=timeout,
    )
    return r.returncode, r.stdout, r.stderr


# --------------------------------------------------------------------------- Start in-process hub for protocol/API tests

os.environ["AGP_BROWSER_TEST_SEAM"] = "1"
hub = B.BrowserHub(bind="127.0.0.1", port=0, lan=False)
srv = B.HubHTTPServer(("127.0.0.1", 0), hub)
hub.port = int(srv.server_address[1])
hub.server = srv
hub.write_hub_json()
srv_thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
srv_thread.start()

ext_local: FakeExtension | None = None
ext_remote: FakeExtension | None = None
ext_remote2: FakeExtension | None = None

try:
    PORT = hub.port
    API_HDR = {"X-AGP-Token": hub.api_token}

    # ── 1. Install page & /extension.zip ──
    st, _, body = http_req(PORT, "GET", "/")
    html_text = body.decode("utf-8", errors="replace")
    check("GET / serves install HTML without secrets or api_token",
          st == 200 and "/extension.zip" in html_text and hub.api_token not in html_text, (st, html_text[:200]))

    saved_ext_dir = B.EXT_DIR
    try:
        B.EXT_DIR = os.path.join(SP, "no_such_extension_dir")
        st, _, body = http_req(PORT, "GET", "/extension.zip")
        check("GET /extension.zip returns 404 when extension dir is missing",
              st == 404 and b"not found" in body.lower(), (st, body))

        fake_ext_dir = os.path.join(SP, "fake_ext")
        os.makedirs(fake_ext_dir, exist_ok=True)
        with open(os.path.join(fake_ext_dir, "manifest.json"), "w", encoding="utf-8") as f:
            f.write('{"manifest_version": 3, "name": "Test"}\n')
        B.EXT_DIR = fake_ext_dir
        st, _, body = http_req(PORT, "GET", "/extension.zip")
        zf = zipfile.ZipFile(io.BytesIO(body)) if st == 200 else None
        check("GET /extension.zip returns a valid zip containing manifest.json",
              st == 200 and zf is not None and any(n.endswith("manifest.json") for n in zf.namelist()), st)
    finally:
        B.EXT_DIR = saved_ext_dir

    # ── 2. /api/* auth & loopback protection ──
    st, _, _ = http_req(PORT, "GET", "/api/status")
    check("/api/status rejects missing X-AGP-Token (401)", st == 401, st)
    st, _, _ = http_req(PORT, "GET", "/api/status", headers={"X-AGP-Token": hub.api_token + "-bad"})
    check("/api/status rejects wrong X-AGP-Token (401)", st == 401, st)
    st, _, _ = http_req(
        PORT, "GET", "/api/status",
        headers={"X-AGP-Token": hub.api_token, "X-AGP-Test-Peer-IP": "198.51.100.42"},
    )
    check("/api/status rejects non-loopback peer (403)", st == 403, st)
    st, _, body = http_req(PORT, "GET", "/api/status", headers=API_HDR)
    check("/api/status succeeds with valid loopback + token", st == 200 and json.loads(body)["port"] == PORT, st)

    # Test seam headers/env are ignored when the real socket peer is NOT loopback
    class _FakeConn:
        def getsockname(self):
            return ("192.168.1.10", 8765)

    fake_h = object.__new__(B.HubRequestHandler)
    fake_h.client_address = ("198.51.100.77", 54321)
    fake_h.headers = {"X-AGP-Test-Peer-IP": "127.0.0.1", "X-AGP-Test-Hub-IP": "127.0.0.1"}
    fake_h.connection = _FakeConn()
    os.environ["AGP_BROWSER_TEST_PEER_IP"] = "127.0.0.1"
    try:
        check("Test seam headers and env ignored for non-loopback real peer",
              fake_h._peer_ip() == "198.51.100.77" and fake_h._hub_ip() == "192.168.1.10",
              (fake_h._peer_ip(), fake_h._hub_ip()))
    finally:
        os.environ.pop("AGP_BROWSER_TEST_PEER_IP", None)

    # ── 3. Pairing: valid, one-time, expiry, 5-try 429, re-pair same browser_id ──
    st, _, body = http_req(PORT, "POST", "/api/pair-code", body={}, headers=API_HDR)
    code1 = json.loads(body)["code"]
    check("POST /api/pair-code returns 6-digit code", st == 200 and len(code1) == 6 and code1.isdigit(), body)

    st, _, body = http_req(PORT, "POST", "/pair", body={
        "code": code1, "browser_id": "ext-local-1", "name": "Workstation", "ua": "Chrome/142.0 Windows"
    })
    pair1 = json.loads(body)
    check("POST /pair with valid code returns token, hub, browser id b1",
          st == 200 and pair1.get("token") and pair1.get("browser", {}).get("id") == "b1" and pair1.get("hub", {}).get("id") == hub.hub_id,
          pair1)

    st, _, _ = http_req(PORT, "POST", "/pair", body={
        "code": code1, "browser_id": "ext-other", "name": "Reuse"
    })
    check("POST /pair rejects reused one-time code", st == 403, st)

    # Expiry test
    os.environ["AGP_BROWSER_PAIR_TTL"] = "0.15"
    try:
        _, _, b_exp = http_req(PORT, "POST", "/api/pair-code", body={}, headers=API_HDR)
        exp_code = json.loads(b_exp)["code"]
        time.sleep(0.25)
        st, _, _ = http_req(PORT, "POST", "/pair", body={"code": exp_code, "browser_id": "ext-exp", "name": "Late"})
        check("POST /pair rejects expired code", st == 403, st)
    finally:
        os.environ.pop("AGP_BROWSER_PAIR_TTL", None)

    # Rate limit: 5 wrong attempts from a distinct IP -> 6th returns 429
    rl_hdr = {"X-AGP-Test-Peer-IP": "198.51.100.99"}
    statuses = []
    for _ in range(5):
        s, _, _ = http_req(PORT, "POST", "/pair", body={"code": "000000", "browser_id": "x"}, headers=rl_hdr)
        statuses.append(s)
    s6, _, _ = http_req(PORT, "POST", "/pair", body={"code": "000000", "browser_id": "x"}, headers=rl_hdr)
    check("POST /pair rate-limits after 5 wrong tries per IP (429)",
          all(s == 403 for s in statuses) and s6 == 429, (statuses, s6))

    # Re-pairing same browser_id replaces token and preserves id b1
    old_token_b1 = pair1["token"]
    _, _, b_code2 = http_req(PORT, "POST", "/api/pair-code", body={}, headers=API_HDR)
    code2 = json.loads(b_code2)["code"]
    st, _, body = http_req(PORT, "POST", "/pair", body={
        "code": code2, "browser_id": "ext-local-1", "name": "Workstation", "ua": "Chrome/142.0 Windows"
    })
    pair1_new = json.loads(body)
    token_b1 = pair1_new["token"]
    check("Re-pairing same browser_id keeps id b1 and rotates token",
          st == 200 and pair1_new["browser"]["id"] == "b1" and token_b1 != old_token_b1, pair1_new)

    # ── 4. WebSocket security & RFC 6455 framing ──
    st, _, body, _ = FakeWSClient.connect(PORT, origin="https://evil.example")
    check("WS /ext rejects bad Origin with 403", st == 403 and b"bad_origin" in body, (st, body))
    st, _, _, _ = FakeWSClient.connect(PORT, origin=None)
    check("WS /ext rejects missing Origin with 403", st == 403, st)

    # Old rotated token rejected
    st, _, _, ws_bad = FakeWSClient.connect(PORT)
    assert ws_bad is not None
    ws_bad.send_json({"type": "hello", "token": old_token_b1, "browser_id": "ext-local-1", "name": "Old"})
    err_msg = ws_bad.recv_json()
    ws_bad.close()
    check("WS /ext rejects old/invalid token with unpaired error",
          err_msg is not None and err_msg.get("type") == "error" and err_msg.get("code") == "unpaired", err_msg)

    # Bad hello rejected
    st, _, _, ws_bh = FakeWSClient.connect(PORT)
    assert ws_bh is not None
    ws_bh.send_json({"type": "not_hello"})
    bh_msg = ws_bh.recv_json()
    ws_bh.close()
    check("WS /ext rejects non-hello first message with bad_hello",
          bh_msg is not None and bh_msg.get("code") == "bad_hello", bh_msg)

    # Unmasked client frame rejected
    st, _, _, ws_unmasked = FakeWSClient.connect(PORT)
    assert ws_unmasked is not None
    ws_unmasked.send_frame(0x1, b'{"type":"hello"}', mask=False)
    closed_after_unmasked = ws_unmasked.recv_json(timeout=2.0) is None
    ws_unmasked.close()
    check("WS /ext rejects unmasked client frame", closed_after_unmasked)

    # Fragmentation + interleaved WS ping/pong + JSON ping/pong + >=1 MB frame + close
    st, _, _, ws_proto = FakeWSClient.connect(PORT)
    assert ws_proto is not None
    hello_bytes = json.dumps({
        "type": "hello", "token": token_b1, "browser_id": "ext-local-1", "name": "Workstation"
    }).encode("utf-8")
    mid = len(hello_bytes) // 2
    ws_proto.send_frame(0x1, hello_bytes[:mid], mask=True, fin=False)
    # Interleave a WS ping control frame between fragments
    ws_proto.send_frame(0x9, b"hb", mask=True, fin=True)
    ws_proto.send_frame(0x0, hello_bytes[mid:], mask=True, fin=True)
    # Expect pong frame for "hb" and welcome text frame
    got_ws_pong = False
    got_welcome = None
    for _ in range(3):
        fin, op, pl = ws_proto.recv_frame(timeout=3.0)
        if op == 0xA and pl == b"hb":
            got_ws_pong = True
        elif op == 0x1:
            got_welcome = json.loads(pl.decode("utf-8"))
        if got_ws_pong and got_welcome:
            break
    check("WS fragmented hello + interleaved ping/pong succeeds",
          got_ws_pong and got_welcome is not None and got_welcome.get("type") == "welcome"
          and got_welcome["you"]["where"] == "local", (got_ws_pong, got_welcome))

    # JSON keepalive ping/pong
    ws_proto.send_json({"type": "ping"})
    jpong = ws_proto.recv_json(timeout=3.0)
    check("JSON ping → pong keepalive", jpong == {"type": "pong"}, jpong)

    # >= 1 MB frame round-trip (1.2 MB payload in result)
    big_blob = base64.b64encode(b"\xff\xd8\xff" + os.urandom(900_000)).decode("ascii")
    assert len(big_blob) > 1_100_000

    def _big_responder() -> None:
        cmd = ws_proto.recv_json(timeout=5.0)
        if cmd and cmd.get("type") == "cmd":
            ws_proto.send_json({"type": "result", "id": cmd["id"], "ok": True, "data": {"data": big_blob, "width": 1280, "height": 800}})

    t_big = threading.Thread(target=_big_responder, daemon=True)
    t_big.start()
    st, _, body = http_req(PORT, "POST", "/api/call", body={"browser": "b1", "op": "screenshot", "args": {}}, headers=API_HDR, timeout=15.0)
    t_big.join(timeout=5.0)
    big_res = json.loads(body)
    check("WS handles >= 1 MB frame (>1.1 MB base64 screenshot)",
          st == 200 and big_res.get("ok") and len(big_res["data"]["data"]) == len(big_blob), (st, big_res.get("ok")))

    # Clean close frame (0x8)
    ws_proto.send_frame(0x8, struct.pack("!H", 1000), mask=True)
    _, close_op, _ = ws_proto.recv_frame(timeout=3.0)
    ws_proto.sock.close()
    check("WS close handshake replies with close opcode (0x8)", close_op == 0x8, close_op)
    time.sleep(0.1)

    # ── 5. Pair two remote browsers + connect local & remote FakeExtensions ──
    _, _, b_c3 = http_req(PORT, "POST", "/api/pair-code", body={}, headers=API_HDR)
    _, _, b_p2 = http_req(PORT, "POST", "/pair", body={
        "code": json.loads(b_c3)["code"], "browser_id": "ext-remote-mac", "name": "MacBook", "ua": "Chrome/142.0 Macintosh"
    }, headers={"X-AGP-Test-Peer-IP": "198.51.100.23"})
    token_b2 = json.loads(b_p2)["token"]

    _, _, b_c4 = http_req(PORT, "POST", "/api/pair-code", body={}, headers=API_HDR)
    _, _, b_p3 = http_req(PORT, "POST", "/pair", body={
        "code": json.loads(b_c4)["code"], "browser_id": "ext-remote-tab", "name": "iPad Chrome", "ua": "Chrome/142.0 Linux"
    }, headers={"X-AGP-Test-Peer-IP": "198.51.100.24"})
    token_b3 = json.loads(b_p3)["token"]

    sample_jpg = b"\xff\xd8\xff\xe0" + b"FAKEJPEGDATA" * 10 + b"\xff\xd9"
    sample_b64 = base64.b64encode(sample_jpg).decode("ascii")

    def make_handler(tag: str, hang_ops: set[str] | None = None):
        def _handle(cmd: dict):
            op = cmd["op"]
            args = cmd.get("args") or {}
            if hang_ops and op in hang_ops:
                return None
            if op == "tabs":
                return {"type": "result", "id": cmd["id"], "ok": True, "data": {
                    "tabs": [{"tabId": 812, "windowId": 1, "url": "https://example.com", "title": f"{tag} Page", "active": True, "agent": True}]
                }}
            if op == "open":
                return {"type": "result", "id": cmd["id"], "ok": True, "data": {
                    "tabId": 812, "url": args.get("url", ""), "title": "Loaded", "status": "complete"
                }}
            if op == "snapshot":
                snap_data = {
                    "tabId": 812, "url": "https://example.com", "title": "Example", "text": '- button "Sign in" [r1]', "refs": 1
                }
                if args.get("find") == "note-probe":
                    snap_data["note"] = "page note from extension"
                return {"type": "result", "id": cmd["id"], "ok": True, "data": snap_data}
            if op == "click":
                return {"type": "result", "id": cmd["id"], "ok": True, "data": {
                    "tabId": 812, "url": "https://example.com", "title": "Example", "x": 10, "y": 20,
                    "input": "dom", "note": "the agent window is hidden behind other windows"
                }}
            if op == "screenshot":
                return {"type": "result", "id": cmd["id"], "ok": True, "data": {
                    "tabId": 812, "url": "https://example.com", "title": "Example", "data": sample_b64, "width": 800, "height": 600
                }}
            if op == "eval":
                return {"type": "result", "id": cmd["id"], "ok": False, "code": "not_allowed", "error": "Allow JavaScript is off"}
            if op == "dialog":
                return {"type": "result", "id": cmd["id"], "ok": True, "data": {
                    "tabId": 812, "url": "https://example.com", "title": "Example", "accepted": bool(args.get("accept")),
                    "dialog": {"type": "beforeunload", "message": "Changes may not be saved", "url": "https://example.com"}}}
            if op == "hover" and args.get("ref") in ("busy", "dlg"):
                busy = args["ref"] == "busy"
                return {"type": "result", "id": cmd["id"], "ok": False, "code": "page_busy" if busy else "dialog",
                        "error": "Tab 812 didn't answer" if busy else "Tab 812 shows a «Leave site?» dialog"}
            return {"type": "result", "id": cmd["id"], "ok": True, "data": {"tabId": 812, "echo": op, "args": args}}
        return _handle

    ext_remote = FakeExtension(
        PORT, token_b2, "ext-remote-mac", "MacBook",
        make_handler("MacBook", hang_ops={"wait"}),
        extra_headers={"X-AGP-Test-Peer-IP": "198.51.100.23", "X-AGP-Test-Hub-IP": "127.0.0.1"},
    )
    w_rem = ext_remote.start()
    check("Remote extension welcome reports where='remote' and its IP",
          w_rem is not None and w_rem["you"] == {"id": "b2", "where": "remote", "ip": "198.51.100.23"}, w_rem)

    # Single connected browser (only remote b2): omitted selector picks it
    st, _, body = http_req(PORT, "POST", "/api/call", body={"op": "snapshot", "args": {"mode": "tree"}}, headers=API_HDR)
    r_single = json.loads(body)
    check("Browser selection: omitted picks the only connected browser (b2)",
          r_single.get("ok") and r_single["browser"]["id"] == "b2", r_single)

    # Connect second remote browser (b2 + b3, no local): omitted must error listing both
    ext_remote2 = FakeExtension(
        PORT, token_b3, "ext-remote-tab", "iPad Chrome",
        make_handler("iPad"),
        extra_headers={"X-AGP-Test-Peer-IP": "198.51.100.24", "X-AGP-Test-Hub-IP": "127.0.0.1"},
    )
    ext_remote2.start()
    st, _, body = http_req(PORT, "POST", "/api/call", body={"op": "snapshot", "args": {"mode": "tree"}}, headers=API_HDR)
    r_amb = json.loads(body)
    check("Browser selection: 2 remote browsers + omitted returns error listing both",
          not r_amb.get("ok") and r_amb.get("code") == "ambiguous_browser"
          and "b2" in r_amb.get("error", "") and "b3" in r_amb.get("error", "")
          and "198.51.100.23" in r_amb.get("error", ""), r_amb)

    # browserHub.default picks b3 when omitted
    B.save_hub_settings(default="b3")
    st, _, body = http_req(PORT, "POST", "/api/call", body={"op": "snapshot", "args": {"mode": "tree"}}, headers=API_HDR)
    r_def = json.loads(body)
    check("Browser selection: browserHub.default picks b3 when omitted",
          r_def.get("ok") and r_def["browser"]["id"] == "b3", r_def)
    B.save_hub_settings(default=None)

    # Connect local browser b1: with 1 local + 2 remote and no default, omitted picks the only local
    ext_local = FakeExtension(PORT, token_b1, "ext-local-1", "Workstation", make_handler("Workstation"))
    w_loc = ext_local.start()
    check("Local extension welcome reports where='local'",
          w_loc is not None and w_loc["you"]["where"] == "local", w_loc)

    st, _, body = http_req(PORT, "POST", "/api/call", body={"op": "snapshot", "args": {"mode": "tree"}}, headers=API_HDR)
    r_loc_auto = json.loads(body)
    check("Browser selection: omitted picks the only local browser when multiple connected",
          r_loc_auto.get("ok") and r_loc_auto["browser"]["id"] == "b1", r_loc_auto)

    # Explicit selectors: id, name substring (case-insensitive), local, remote (ambiguous with 2 remotes)
    _, _, b_by_name = http_req(PORT, "POST", "/api/call", body={"browser": "macb", "op": "snapshot", "args": {}}, headers=API_HDR)
    check("Browser selection: case-insensitive name substring matches MacBook (b2)",
          json.loads(b_by_name)["browser"]["id"] == "b2", b_by_name)
    _, _, b_by_loc = http_req(PORT, "POST", "/api/call", body={"browser": "local", "op": "snapshot", "args": {}}, headers=API_HDR)
    check("Browser selection: 'local' picks b1", json.loads(b_by_loc)["browser"]["id"] == "b1", b_by_loc)
    _, _, b_by_rem = http_req(PORT, "POST", "/api/call", body={"browser": "remote", "op": "snapshot", "args": {}}, headers=API_HDR)
    check("Browser selection: 'remote' with 2 remotes is ambiguous", json.loads(b_by_rem).get("code") == "ambiguous_browser", b_by_rem)

    ext_remote2.stop()
    ext_remote2 = None
    time.sleep(0.1)
    _, _, b_by_rem1 = http_req(PORT, "POST", "/api/call", body={"browser": "remote", "op": "snapshot", "args": {}}, headers=API_HDR)
    check("Browser selection: 'remote' with 1 remote picks b2", json.loads(b_by_rem1)["browser"]["id"] == "b2", b_by_rem1)

    # ── 6. localhost rewrite for remote browser: closed port error, --force, open port rewrite ──
    # Find a closed port on 127.0.0.1
    tmp_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    tmp_sock.bind(("127.0.0.1", 0))
    closed_port = tmp_sock.getsockname()[1]
    tmp_sock.close()

    before_cmds = len(ext_remote.received_cmds)
    _, _, b_closed = http_req(PORT, "POST", "/api/call", body={
        "browser": "b2", "op": "open", "args": {"url": f"http://localhost:{closed_port}/app"}
    }, headers=API_HDR)
    r_closed = json.loads(b_closed)
    check("Remote open localhost on closed port fails without navigating and mentions 0.0.0.0",
          not r_closed.get("ok") and r_closed.get("code") == "localhost_only"
          and "0.0.0.0" in r_closed.get("error", "") and len(ext_remote.received_cmds) == before_cmds, r_closed)

    # With force=True it navigates anyway with rewritten URL
    _, _, b_force = http_req(PORT, "POST", "/api/call", body={
        "browser": "b2", "op": "open", "args": {"url": f"http://localhost:{closed_port}/app", "force": True}
    }, headers=API_HDR)
    r_force = json.loads(b_force)
    check("Remote open localhost with force=True navigates with rewritten URL",
          r_force.get("ok") and r_force["data"]["url"] == f"http://127.0.0.1:{closed_port}/app"
          and "another device" in r_force.get("note", ""), r_force)

    # Open TCP listener on 127.0.0.1 -> remote open rewrites and succeeds with note
    open_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    open_sock.bind(("127.0.0.1", 0))
    open_sock.listen(5)
    open_port = open_sock.getsockname()[1]
    try:
        _, _, b_open = http_req(PORT, "POST", "/api/call", body={
            "browser": "b2", "op": "open", "args": {"url": f"http://localhost:{open_port}/hello"}
        }, headers=API_HDR)
        r_open = json.loads(b_open)
        check("Remote open localhost on reachable port rewrites URL and adds note",
              r_open.get("ok") and r_open["data"]["url"] == f"http://127.0.0.1:{open_port}/hello"
              and f"localhost:{open_port}" in r_open.get("note", "")
              and "another device" in r_open.get("note", ""), r_open)
    finally:
        open_sock.close()

    # Local browser does NOT rewrite localhost
    _, _, b_loc_open = http_req(PORT, "POST", "/api/call", body={
        "browser": "b1", "op": "open", "args": {"url": f"http://localhost:{closed_port}/local"}
    }, headers=API_HDR)
    r_loc_open = json.loads(b_loc_open)
    check("Local open localhost does NOT rewrite URL",
          r_loc_open.get("ok") and r_loc_open["data"]["url"] == f"http://localhost:{closed_port}/local"
          and not r_loc_open.get("note"), r_loc_open)

    # ── 7. Timeout & CLI commands (header line, exit codes, screenshot in shots/) ──
    rc_to, out_to, err_to = run_cli("act", "--browser", "b2", "--timeout", "0.3", "wait", "--ms", "5000")
    check("CLI timeout returns exit code 3", rc_to == 3 and "Timed out" in err_to, (rc_to, out_to, err_to))

    rc_na, out_na, err_na = run_cli("act", "--browser", "b2", "eval", "1+1")
    check("CLI not_allowed returns exit code 2 with Allow JavaScript site-list hint",
          rc_na == 2 and "JavaScript" in err_na
          and "Only on these sites" in err_na and "extension settings" in err_na,
          (rc_na, out_na, err_na))

    rc_naj, out_naj, err_naj = run_cli("act", "--json", "--browser", "b2", "eval", "1+1")
    naj_obj = json.loads(out_naj) if out_naj.strip().startswith("{") else {}
    check("CLI eval not_allowed --json returns exit code 2 with hint field",
          rc_naj == 2 and naj_obj.get("code") == "not_allowed"
          and "Only on these sites" in str(naj_obj.get("hint", "")),
          (rc_naj, out_naj, err_naj))

    # a dialog: the hub sends its time limit with each command; `act dialog` answers; dialog → 2, page_busy → 3
    rc_dlg, out_dlg, err_dlg = run_cli("act", "--browser", "b2", "--timeout", "12", "dialog", "--accept")
    dlg_cmd = next((c for c in reversed(ext_remote.received_cmds) if c.get("op") == "dialog"), {})
    check("CLI act dialog --accept answers the dialog; the command carries the hub's limit as timeout_ms",
          rc_dlg == 0 and "accepted beforeunload dialog: Changes may not be saved" in out_dlg
          and dlg_cmd.get("args") == {"accept": True} and dlg_cmd.get("timeout_ms") == 12000,
          (rc_dlg, out_dlg, err_dlg, dlg_cmd))
    rc_dlb, _, err_dlb = run_cli("act", "--browser", "b2", "hover", "dlg")
    rc_bsy, _, err_bsy = run_cli("act", "--browser", "b2", "hover", "busy")
    check("CLI: a tab waiting on a dialog exits 2 (answer it), a page that doesn't answer exits 3 (like a timeout)",
          rc_dlb == 2 and "Leave site?" in err_dlb and rc_bsy == 3 and "didn't answer" in err_bsy,
          (rc_dlb, err_dlb, rc_bsy, err_bsy))

    rc_tree, out_tree, err_tree = run_cli("page", "--browser", "b2", "--tree")
    first_line = out_tree.splitlines()[0] if out_tree.splitlines() else ""
    check("CLI page --tree prints spec header line and tree body",
          rc_tree == 0 and first_line == 'b2 remote "MacBook" 198.51.100.23 · tab 812 · https://example.com · "Example"'
          and 'button "Sign in" [r1]' in out_tree, (rc_tree, out_tree, err_tree))

    rc_pnote, out_pnote, err_pnote = run_cli("page", "--browser", "b2", "--find", "note-probe")
    pnote_lines = out_pnote.splitlines()
    check("CLI page prints data.note right after the header line",
          rc_pnote == 0 and len(pnote_lines) >= 2 and pnote_lines[1] == "page note from extension",
          (rc_pnote, out_pnote, err_pnote))

    rc_anote, out_anote, err_anote = run_cli("act", "--browser", "b2", "click", "r1")
    anote_lines = out_anote.splitlines()
    check("CLI act prints data.note right after the header line",
          rc_anote == 0 and len(anote_lines) >= 2
          and "hidden behind other windows" in anote_lines[1],
          (rc_anote, out_anote, err_anote))

    # The command says which agent sent it (owner), so the extension keeps each agent in its own tab
    no_owner = {"AGP_BROWSER_OWNER": "", "AGP_BROWSER_PARENT": "", "ANTIGRAVITY_CONVERSATION_ID": "",
                "CLAUDE_CODE_SESSION_ID": ""}

    def last_cmd(op: str) -> dict:
        got = [c for c in ext_remote.received_cmds if c.get("op") == op]
        return got[-1] if got else {}

    rc_ow, out_ow, err_ow = run_cli("act", "--browser", "b2", "activate",
                                    env={**no_owner, "ANTIGRAVITY_CONVERSATION_ID": "conv-a1"})
    cmd_ow = last_cmd("activate")
    check("CLI from an Antigravity agent's terminal: the command's owner is its conversation, activate has no focus",
          rc_ow == 0 and cmd_ow.get("owner") == "ag:conv-a1" and "focus" not in (cmd_ow.get("args") or {}),
          (rc_ow, out_ow, err_ow, cmd_ow))
    rc_ow2, _, err_ow2 = run_cli("act", "--browser", "b2", "activate", "--focus",
                                 env={**no_owner, "CLAUDE_CODE_SESSION_ID": "sess-9",
                                      "AGP_BROWSER_OWNER": "  explicit \n owner ", "AGP_BROWSER_PARENT": "ag:top"})
    cmd_ow2 = last_cmd("activate")
    check("CLI: AGP_BROWSER_OWNER wins (one line) with its parent (a subagent's), activate --focus asks to raise "
          "the window",
          rc_ow2 == 0 and cmd_ow2.get("owner") == "explicit owner" and cmd_ow2.get("parent") == "ag:top"
          and (cmd_ow2.get("args") or {}).get("focus") is True,
          (rc_ow2, err_ow2, cmd_ow2))
    rc_ow3, _, _ = run_cli("act", "--browser", "b2", "back", env={**no_owner, "CLAUDE_CODE_SESSION_ID": "sess-9"})
    check("CLI from Claude Code: the owner is its session", rc_ow3 == 0 and last_cmd("back").get("owner") == "cc:sess-9",
          last_cmd("back"))
    rc_ow4, _, _ = run_cli("act", "--browser", "b2", "forward", env=no_owner)
    check("CLI that can't tell who it is: no owner in the command",
          rc_ow4 == 0 and "owner" not in last_cmd("forward"), last_cmd("forward"))
    _, _, b_api_ow = http_req(PORT, "POST", "/api/call", headers=API_HDR, body={
        "browser": "b2", "op": "reload", "args": {}, "owner": ["not", "a", "string"], "parent": "ag:p"})
    check("/api/call ignores an owner that isn't a string, and a parent without an owner",
          json.loads(b_api_ow).get("ok") and "owner" not in last_cmd("reload") and "parent" not in last_cmd("reload"),
          (b_api_ow, last_cmd("reload")))

    rc_shot, out_shot, err_shot = run_cli("page", "--browser", "b2", "--shot")
    shot_files = [f for f in os.listdir(SHOTS_DIR) if f.endswith(".jpg")] if os.path.isdir(SHOTS_DIR) else []
    saved_ok = False
    if shot_files:
        with open(os.path.join(SHOTS_DIR, shot_files[0]), "rb") as sf:
            saved_ok = sf.read() == sample_jpg
    check("CLI page --shot saves decoded JPEG into browser/shots/ and prints path",
          rc_shot == 0 and len(shot_files) == 1 and saved_ok and shot_files[0] in out_shot,
          (rc_shot, out_shot, err_shot, shot_files))

    rc_list, out_list, err_list = run_cli("list")
    check("CLI list shows connected and offline browsers",
          rc_list == 0 and 'b2  remote  "MacBook"  198.51.100.23' in out_list
          and "1 agent tab" in out_list and "b3" in out_list and "offline" in out_list, (rc_list, out_list, err_list))

    rc_fgt, out_fgt, _ = run_cli("forget", "b3")
    check("CLI forget removes paired browser b3", rc_fgt == 0 and "Forgot b3" in out_fgt, (rc_fgt, out_fgt))

    # ── 8. v2: /discover, /agp-connect, auto-pairing, Antigravity detection & hub_state ──
    st_disc, hdr_disc, body_disc = http_req(PORT, "GET", "/discover")
    disc = json.loads(body_disc) if body_disc else {}
    hdr_disc_low = {k.lower(): v for k, v in hdr_disc.items()}
    check("GET /discover returns hub metadata with CORS * and no secrets",
          st_disc == 200 and hdr_disc_low.get("access-control-allow-origin") == "*"
          and disc.get("agp_hub") == 1 and isinstance(disc.get("hub"), dict)
          and disc["hub"].get("id") == hub.hub_id and bool(disc["hub"].get("version"))
          and disc.get("lan") is False and disc.get("port") == PORT
          and hub.api_token not in body_disc.decode("utf-8", errors="replace"),
          (st_disc, hdr_disc_low, disc))
    check("GET /discover tells the extension folder's version (the extension reloads itself to a newer one)",
          disc.get("extension_version") == B._extension_version(B.extension_dir()) and bool(disc.get("extension_version")),
          disc)
    _, _, body_st = http_req(PORT, "GET", "/api/status", headers=API_HDR)
    st_ver = json.loads(body_st) if body_st else {}
    check("GET /api/status tells the code version the hub runs (an installer restarts an older hub)",
          st_ver.get("version") == B._plugin_version() and st_ver.get("extension_version") == disc.get("extension_version"),
          st_ver)
    order: list = []
    real_copy = B.shutil.copy2
    sync_src, sync_dst = os.path.join(SP, "ext-sync-src"), os.path.join(SP, "ext-sync-dst")
    for rel in ("manifest.json", "a.js", "z.js", "icons/i.png"):
        os.makedirs(os.path.dirname(os.path.join(sync_src, rel)), exist_ok=True)
        with open(os.path.join(sync_src, rel), "w", encoding="utf-8") as f:
            f.write(rel)
    B.shutil.copy2 = lambda s, d, *a, **k: (order.append(os.path.relpath(d, sync_dst)), real_copy(s, d, *a, **k))[1]
    try:
        n_sync = B._sync_extension_dir(sync_src, sync_dst)
    finally:
        B.shutil.copy2 = real_copy
    check("the extension folder's sync writes manifest.json last (its version is the reload signal)",
          n_sync == 4 and order[-1] == "manifest.json" and len(order) == 4, order)

    st_opt, hdr_opt, _ = http_req(PORT, "OPTIONS", "/discover")
    hdr_opt_low = {k.lower(): v for k, v in hdr_opt.items()}
    check("OPTIONS /discover returns 204 with CORS *",
          st_opt == 204 and hdr_opt_low.get("access-control-allow-origin") == "*", (st_opt, hdr_opt_low))

    st_idx, _, body_idx = http_req(PORT, "GET", "/")
    idx_html = body_idx.decode("utf-8", errors="replace")
    check("LAN page GET / includes Connect this browser link to /agp-connect",
          st_idx == 200 and 'href="/agp-connect"' in idx_html and "Connect this browser" in idx_html, idx_html[:300])

    st_red, hdr_red, _ = http_req(PORT, "GET", "/connect")
    hdr_red_low = {k.lower(): v for k, v in hdr_red.items()}
    check("GET /connect redirects to /agp-connect",
          st_red == 302 and hdr_red_low.get("location") == "/agp-connect", (st_red, hdr_red_low))

    st_conn, _, body_conn = http_req(PORT, "GET", "/agp-connect", headers={"Host": "198.51.100.5:8765"})
    conn_html = body_conn.decode("utf-8", errors="replace")
    check("GET /agp-connect embeds hub address, name and id for the content script",
          st_conn == 200 and 'data-agp-hub-address="198.51.100.5:8765"' in conn_html
          and 'name="agp-hub-address" content="198.51.100.5:8765"' in conn_html
          and hub.hub_id in conn_html, conn_html[:400])

    # Auto-pairing: loopback + exact pinned Origin -> succeeds without code
    pinned_origin = f"chrome-extension://{B.EXTENSION_ID}"
    st_ap, _, body_ap = http_req(
        PORT, "POST", "/pair",
        body={"browser_id": "auto-local-uuid", "name": "Auto Local Chrome"},
        headers={"Origin": pinned_origin},
    )
    ap_data = json.loads(body_ap) if body_ap else {}
    check("POST /pair without code succeeds for loopback + exact pinned Origin (auto: true)",
          st_ap == 200 and ap_data.get("auto") is True and bool(ap_data.get("token"))
          and isinstance(ap_data.get("browser"), dict) and bool(ap_data["browser"].get("id")),
          (st_ap, ap_data))

    # Auto-pairing: loopback + foreign Origin -> rejected (code required)
    st_ap_for, _, body_ap_for = http_req(
        PORT, "POST", "/pair",
        body={"browser_id": "foreign-ext-uuid", "name": "Other Ext"},
        headers={"Origin": "chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
    )
    check("POST /pair without code rejects foreign extension Origin on loopback",
          st_ap_for == 403 and json.loads(body_ap_for).get("error") == "invalid_code",
          (st_ap_for, body_ap_for))

    # Auto-pairing: LAN peer with exact pinned Origin -> rejected (code required)
    st_ap_lan, _, body_ap_lan = http_req(
        PORT, "POST", "/pair",
        body={"browser_id": "lan-spoof-uuid", "name": "LAN Spoof"},
        headers={"Origin": pinned_origin, "X-AGP-Test-Peer-IP": "198.51.100.77"},
    )
    check("POST /pair without code rejects LAN peer even with exact pinned Origin",
          st_ap_lan == 403 and json.loads(body_ap_lan).get("error") == "invalid_code",
          (st_ap_lan, body_ap_lan))

    # AGP_BROWSER_EXTENSION_ID override
    os.environ["AGP_BROWSER_EXTENSION_ID"] = "customtestextensionid1234567890ab"
    try:
        st_ov_ok, _, b_ov_ok = http_req(
            PORT, "POST", "/pair",
            body={"browser_id": "override-ext-uuid", "name": "Override Ext"},
            headers={"Origin": "chrome-extension://customtestextensionid1234567890ab"},
        )
        st_ov_no, _, _ = http_req(
            PORT, "POST", "/pair",
            body={"browser_id": "override-ext-uuid2", "name": "Old Ext"},
            headers={"Origin": pinned_origin},
        )
        check("AGP_BROWSER_EXTENSION_ID overrides pinned extension ID",
              st_ov_ok == 200 and json.loads(b_ov_ok).get("auto") is True and st_ov_no == 403,
              (st_ov_ok, st_ov_no))
    finally:
        os.environ.pop("AGP_BROWSER_EXTENSION_ID", None)

    # Antigravity Desktop / CLI detection via test seam + GET /api/antigravity + welcome + hub_state push
    ag_file = os.path.join(SP, "ag_detect.json")
    ag_v1 = {
        "desktop": {"running": True, "version": "2.35.1"},
        "cli": {"installed": True, "path": "/usr/local/bin/agy", "version": "1.5.22"},
    }
    with open(ag_file, "w", encoding="utf-8") as f:
        json.dump(ag_v1, f)
    os.environ["AGP_BROWSER_TEST_ANTIGRAVITY"] = ag_file
    os.environ["AGP_BROWSER_AG_POLL_INTERVAL"] = "0.1"
    try:
        st_ag_unauth, _, _ = http_req(PORT, "GET", "/api/antigravity")
        check("GET /api/antigravity requires auth", st_ag_unauth == 401, st_ag_unauth)

        st_ag1, _, b_ag1 = http_req(PORT, "GET", "/api/antigravity", headers=API_HDR)
        ag1_resp = json.loads(b_ag1).get("antigravity") if b_ag1 else {}
        check("GET /api/antigravity reports desktop+cli with default=desktop",
              st_ag1 == 200 and ag1_resp.get("default") == "desktop"
              and ag1_resp.get("desktop", {}).get("running") is True
              and ag1_resp.get("desktop", {}).get("version") == "2.35.1"
              and ag1_resp.get("cli", {}).get("installed") is True
              and ag1_resp.get("cli", {}).get("version") == "1.5.22",
              (st_ag1, ag1_resp))

        check("welcome message carries antigravity detection object",
              isinstance(ext_local.welcome, dict) and isinstance(ext_local.welcome.get("antigravity"), dict)
              and "desktop" in ext_local.welcome["antigravity"] and "cli" in ext_local.welcome["antigravity"],
              ext_local.welcome)

        # Start monitor and mutate detection file -> connected extensions receive hub_state
        ext_local.hub_states.clear()
        hub.start_monitor()
        ag_v2 = {
            "desktop": {"running": False, "version": ""},
            "cli": {"installed": True, "path": "/usr/local/bin/agy", "version": "1.5.22"},
        }
        with open(ag_file, "w", encoding="utf-8") as f:
            json.dump(ag_v2, f)
        # The push for the state GET /api/antigravity found above (desktop running) may still be on its way on a slow
        # runner and land after clear(): wait for the push of the new state, not for the first one that arrives.
        def _cli_state_pushed() -> bool:
            return bool(ext_local.hub_states) and ext_local.hub_states[-1].get("antigravity", {}).get("default") == "cli"

        deadline = time.time() + 5.0
        while time.time() < deadline and not _cli_state_pushed():
            time.sleep(0.05)
        check("monitor pushes hub_state to connected browser when antigravity state changes",
              bool(ext_local.hub_states) and ext_local.hub_states[-1].get("type") == "hub_state"
              and ext_local.hub_states[-1].get("antigravity", {}).get("default") == "cli"
              and ext_local.hub_states[-1].get("antigravity", {}).get("desktop", {}).get("running") is False,
              ext_local.hub_states)

        # Neither running/installed -> default is None
        ag_v3 = {
            "desktop": {"running": False, "version": ""},
            "cli": {"installed": False, "path": "", "version": ""},
        }
        with open(ag_file, "w", encoding="utf-8") as f:
            json.dump(ag_v3, f)
        st_ag3, _, b_ag3 = http_req(PORT, "GET", "/api/antigravity", headers=API_HDR)
        ag3_resp = json.loads(b_ag3).get("antigravity") if b_ag3 else {}
        check("detect_antigravity sets default=None when neither desktop nor cli is available",
              st_ag3 == 200 and ag3_resp.get("default") is None, ag3_resp)
    finally:
        hub.stop_monitor()
        os.environ.pop("AGP_BROWSER_TEST_ANTIGRAVITY", None)
        os.environ.pop("AGP_BROWSER_AG_POLL_INTERVAL", None)

    # ── 9. v2: Side-panel chat (agchat.py + WS chat ops + browserHub.chat + guard) ──
    import agchat  # noqa: E402
    import conversation as conv_mod  # noqa: E402
    import guard as guard_mod  # noqa: E402

    # meta (offline fixture so the test never shells out to a real `agy models` CLI)
    os.environ["AGP_BROWSER_TEST_ANTIGRAVITY"] = ag_file
    try:
        ext_remote.chat_msgs.clear()
        ext_local.chat_msgs.clear()
        assert ext_remote.ws is not None and ext_local.ws is not None
        ext_remote.ws.send_json({"type": "chat", "op": "meta"})
        deadline = time.time() + 12.0
        while time.time() < deadline and not ext_remote.chat_msgs:
            time.sleep(0.05)
        meta_msg = ext_remote.chat_msgs[0] if ext_remote.chat_msgs else {}
        check("WS chat meta returns chat_meta with antigravity, workspaces, models, default_model (only to requester)",
              meta_msg.get("type") == "chat_meta" and isinstance(meta_msg.get("antigravity"), dict)
              and isinstance(meta_msg.get("workspaces"), list) and bool(meta_msg.get("models"))
              and meta_msg.get("default_model") == "standard" and not ext_local.chat_msgs,
              (meta_msg, ext_local.chat_msgs))
    finally:
        os.environ.pop("AGP_BROWSER_TEST_ANTIGRAVITY", None)

    # Full send round-trip with fake driver: context block (remote + selection > 4KB + screenshot) -> started -> step -> message -> done
    seen_calls: list[dict] = []

    def _fake_driver(thread, prompt, user_text, workspace, model, via, conversation_id, cancel_event, emit, set_meta):
        seen_calls.append({
            "thread": thread, "prompt": prompt, "user_text": user_text,
            "workspace": workspace, "model": model, "via": via, "prev_cid": conversation_id,
        })
        cid = conversation_id or "conv-fake-001"
        set_meta(cid, "desktop", model)
        emit({"event": "started", "conversation_id": cid, "via": "desktop", "model": model})
        if user_text == "WAIT_FOR_CANCEL":
            emit({"event": "step", "kind": "command", "summary": "sleep 60", "status": "running"})
            cancel_event.wait(timeout=5.0)
            return
        emit({"event": "step", "kind": "read", "summary": "index.html", "status": "done"})
        emit({"event": "message", "role": "agent", "text": f"Echo: {user_text}", "final": True})
        emit({"event": "done", "summary": f"Echo: {user_text}"})

    agchat.set_test_driver(_fake_driver)
    agchat.set_test_projects([{"id": "proj-sp", "name": "TestSP", "roots": [SP]}])
    try:
        ext_remote.chat_msgs.clear()
        ext_local.chat_msgs.clear()
        big_sel = "A" * 5000
        ext_remote.ws.send_json({
            "type": "chat",
            "op": "send",
            "thread": None,
            "text": "Check this button",
            "workspace": SP,
            "model": "standard",
            "via": "auto",
            "context": {
                "tabId": 812,
                "url": "https://example.com/app",
                "title": "Demo App",
                "selection": big_sel,
                "screenshot": True,
            },
        })
        deadline = time.time() + 5.0
        while time.time() < deadline and not any(m.get("event") == "done" for m in ext_remote.chat_msgs):
            time.sleep(0.05)
        ev_names = [m.get("event") for m in ext_remote.chat_msgs]
        tid1 = ext_remote.chat_msgs[0].get("thread") if ext_remote.chat_msgs else ""
        first_prompt = seen_calls[0]["prompt"] if seen_calls else ""
        sel_truncated = ("A" * 4097) not in first_prompt and ("A" * 100) in first_prompt
        check("chat send streams started -> step -> message -> done only to requester",
              ev_names == ["started", "step", "message", "done"] and bool(tid1) and not ext_local.chat_msgs,
              (ev_names, tid1, ext_local.chat_msgs))
        check("chat prompt has remote context block, <=4KB selection, screenshot path, verbatim text, no DELEGATED_MARK",
              'From Chrome b2 (remote: "MacBook", 198.51.100.23), tab 812: https://example.com/app "Demo App"' in first_prompt
              and 'browser="b2" tab=812' in first_prompt
              and sel_truncated
              and "[Screenshot of the current tab saved at:" in first_prompt
              and first_prompt.endswith("\n\nCheck this button")
              and conv_mod.DELEGATED_MARK not in first_prompt
              and not conv_mod.delegated({"users": [{"text": first_prompt}]}),
              first_prompt[:500])

        # Local browser context block
        local_ctx = agchat.build_context_block(
            {"id": "b1", "name": "Local Chrome", "where": "local", "ip": "127.0.0.1"},
            {"tabId": 10, "url": "http://localhost:3000", "title": "Local App"},
        )
        check("build_context_block formats local browser without IP",
              'From Chrome b1 (local: "Local Chrome"), tab 10: http://localhost:3000 "Local App"' in local_ctx
              and 'browser="b1" tab=10' in local_ctx, local_ctx)

        # Continue the same thread -> reuses conversation_id
        ext_remote.chat_msgs.clear()
        ext_remote.ws.send_json({
            "type": "chat", "op": "send", "thread": tid1, "text": "Follow up",
            "workspace": SP, "model": "standard", "via": "auto",
        })
        deadline = time.time() + 5.0
        while time.time() < deadline and not any(m.get("event") == "done" for m in ext_remote.chat_msgs):
            time.sleep(0.05)
        check("continuing same thread reuses conversation_id",
              len(seen_calls) >= 2 and seen_calls[1]["prev_cid"] == "conv-fake-001"
              and seen_calls[1]["thread"] == tid1, seen_calls[1:2])

        # list & history
        ext_remote.chat_msgs.clear()
        ext_remote.ws.send_json({"type": "chat", "op": "list"})
        deadline = time.time() + 3.0
        while time.time() < deadline and not ext_remote.chat_msgs:
            time.sleep(0.05)
        list_msg = ext_remote.chat_msgs[0] if ext_remote.chat_msgs else {}
        check("chat list returns persisted thread metadata",
              list_msg.get("type") == "chat_threads"
              and any(t.get("thread") == tid1 for t in list_msg.get("threads") or []), list_msg)

        ext_remote.chat_msgs.clear()
        ext_remote.ws.send_json({"type": "chat", "op": "history", "thread": tid1})
        deadline = time.time() + 3.0
        while time.time() < deadline and not ext_remote.chat_msgs:
            time.sleep(0.05)
        hist_msg = ext_remote.chat_msgs[0] if ext_remote.chat_msgs else {}
        check("chat history returns persisted events for thread",
              hist_msg.get("type") == "chat_history" and hist_msg.get("thread") == tid1
              and len(hist_msg.get("events") or []) >= 6 and os.path.isfile(agchat.CHATS_JSON), hist_msg)

        # cancel
        ext_remote.chat_msgs.clear()
        ext_remote.ws.send_json({
            "type": "chat", "op": "send", "thread": None, "text": "WAIT_FOR_CANCEL",
            "workspace": SP, "model": "standard", "via": "auto",
        })
        deadline = time.time() + 4.0
        while time.time() < deadline and not any(m.get("event") == "step" for m in ext_remote.chat_msgs):
            time.sleep(0.05)
        cancel_tid = ext_remote.chat_msgs[0].get("thread") if ext_remote.chat_msgs else ""
        ext_remote.ws.send_json({"type": "chat", "op": "cancel", "thread": cancel_tid})
        deadline = time.time() + 4.0
        while time.time() < deadline and not any(m.get("event") == "done" for m in ext_remote.chat_msgs):
            time.sleep(0.05)
        check("chat cancel stops active turn and emits done (Canceled)",
              any(m.get("event") == "done" and m.get("summary") == "Canceled" for m in ext_remote.chat_msgs),
              ext_remote.chat_msgs)

        # browserHub.chat = False -> returns error explaining how to enable
        B.save_hub_settings(chat=False)
        try:
            ext_remote.chat_msgs.clear()
            ext_remote.ws.send_json({"type": "chat", "op": "send", "thread": None, "text": "Hi"})
            deadline = time.time() + 3.0
            while time.time() < deadline and not ext_remote.chat_msgs:
                time.sleep(0.05)
            dis_msg = ext_remote.chat_msgs[0] if ext_remote.chat_msgs else {}
            check("browserHub.chat=false rejects chat with instructions to enable it",
                  dis_msg.get("type") == "chat_event" and dis_msg.get("event") == "error"
                  and "browser-chat on" in str(dis_msg.get("message") or ""), dis_msg)
        finally:
            B.save_hub_settings(chat=True)

        # Guard asks when an agent tries to change browser-chat (even under system_only / Bypass Mode)
        g_rule, _ = guard_mod.analyze_command("python3 memory.py config browser-chat off", system_only=True)
        check("guard protects browser-chat setting in SYSTEM_RULES", g_rule == "browser-lan", g_rule)

        # Unlisted workspace path is refused by ChatManager.send() allowlist
        unlisted_dir = os.path.join(SP, "unlisted-ws-dir")
        os.makedirs(unlisted_dir, exist_ok=True)
        ext_remote.chat_msgs.clear()
        ext_remote.ws.send_json({
            "type": "chat", "op": "send", "thread": None, "text": "Should fail",
            "workspace": unlisted_dir, "model": "standard", "via": "auto",
        })
        deadline = time.time() + 3.0
        while time.time() < deadline and not ext_remote.chat_msgs:
            time.sleep(0.05)
        ref_msg = ext_remote.chat_msgs[0] if ext_remote.chat_msgs else {}
        check("chat send refuses unlisted workspace path with error",
              ref_msg.get("type") == "chat_event" and ref_msg.get("event") == "error"
              and "not allowed" in str(ref_msg.get("message") or "").lower(), ref_msg)
    finally:
        agchat.set_test_driver(None)
        agchat.set_test_projects(None)

    # ── 9b. 0.31.0 delegate.py / client.py / agy_cli.py integration tests ──
    dmod = agchat.load_delegate()
    check("agchat.load_delegate() loads 0.31.0 delegate.py with bound agy_cli",
          dmod is not None and getattr(dmod, "agy_cli", None) is not None
          and getattr(dmod.agy_cli, "d", None) is dmod and hasattr(dmod, "tier_ids"),
          dmod)

    if dmod is not None:
        # Tier resolution uses (family, effort) rules via client.py, never crashes on tuples
        fb_models = agchat._fallback_models(dmod)
        check("_fallback_models uses client.py snapshot and resolves tiers without tuple crash",
              bool(fb_models) and all(isinstance(m.get("id"), str) and "(" not in m["id"] for m in fb_models)
              and any(m.get("tier") in ("fast", "standard", "strong", "ultra") for m in fb_models),
              fb_models[:4])

        # Desktop driver: unpacks 3-tuple from delegate.pick() and sends resolved model id (no DELEGATED_MARK)
        desk_calls: list[dict] = []
        desk_events: list[dict] = []
        desk_done = threading.Event()

        class _FakeDeskDelegate:
            TIERS = dmod.TIERS
            LEGACY_IDS = dmod.LEGACY_IDS
            client = getattr(dmod, "client", None)
            agy_cli = getattr(dmod, "agy_cli", None)
            Failure = dmod.Failure
            pick = staticmethod(dmod.pick)
            rule_id = staticmethod(dmod.rule_id)
            tier_ids = staticmethod(dmod.tier_ids)
            error_text = staticmethod(dmod.error_text)
            approval = staticmethod(dmod.approval)

            @staticmethod
            def fresh_client():
                pass

            @staticmethod
            def discover():
                return object()

            @staticmethod
            def projects():
                return [{"id": "proj-desk-1", "name": "Demo", "roots": [SP]}]

            @staticmethod
            def find_project(_ws):
                return ({"id": "proj-desk-1", "name": "Demo", "roots": [SP]}, SP)

            @staticmethod
            def models(_ls):
                return ([
                    {"id": "gemini-4-hydrogen-medium", "label": "Gemini 4 Hydrogen (Medium)", "enum": "M1",
                     "left": 0.9, "reset": "", "tag": "New", "note": "Fresh"},
                    {"id": "gemini-4-neon-medium", "label": "Gemini 4 Neon (Medium)", "enum": "M2",
                     "left": 0.8, "reset": "", "tag": "", "note": ""},
                ], "gemini-4-hydrogen-medium")

            @staticmethod
            def quota(_ls):
                return []

            @staticmethod
            def agentapi(_ls, args, project):
                desk_calls.append({"args": list(args), "project": project})
                return {"newConversation": {"conversationId": "desk-cid-1"}}

            @staticmethod
            def rpc(_ls, method, body, timeout=20):
                if method == "GetCascadeTrajectorySteps":
                    return {"steps": [
                        {"type": "CORTEX_STEP_TYPE_PLANNER_RESPONSE", "status": "CORTEX_STEP_STATUS_DONE",
                         "plannerResponse": {"response": "PONG"}},
                    ]}
                return {}

            @staticmethod
            def listed(_ls, _cid):
                return {"status": "CASCADE_RUN_STATUS_IDLE", "stepCount": 1}

            @staticmethod
            def idle_state(_ls, _pseudo, _summary):
                return "done"

        orig_load_delegate = agchat.load_delegate
        agchat.load_delegate = lambda: _FakeDeskDelegate  # type: ignore[assignment]
        try:
            cm_desk = agchat.ChatManager(
                antigravity_fn=lambda: {
                    "desktop": {"running": True, "version": "2.35.2"},
                    "cli": {"installed": False, "path": "", "version": ""},
                    "default": "desktop",
                },
                chats_path=os.path.join(SP, "chats-desk.json"),
            )
            desk_meta = cm_desk.meta()
            check("Desktop meta() includes live model tags/notes and resolved tier",
                  any(m.get("id") == "gemini-4-hydrogen-medium" and m.get("tag") == "New"
                      and m.get("note") == "Fresh" and bool(m.get("tier")) for m in desk_meta.get("models") or []),
                  desk_meta.get("models"))

            def _emit_desk(ev: dict) -> None:
                desk_events.append(ev)
                if ev.get("event") in ("done", "error"):
                    desk_done.set()

            cm_desk.send(
                {"text": "Reply PONG", "workspace": SP, "model": "standard", "via": "desktop"},
                {"id": "b1", "name": "Chrome", "where": "local"},
                _emit_desk,
            )
            desk_done.wait(timeout=5.0)
            new_args = desk_calls[0]["args"] if desk_calls else []
            check("Desktop driver unpacks pick() 3-tuple and passes resolved model id (no DELEGATED_MARK)",
                  bool(desk_calls) and "--model=gemini-4-hydrogen-medium" in new_args
                  and conv_mod.DELEGATED_MARK not in new_args[-1]
                  and any(e.get("event") == "done" and e.get("summary") == "PONG" for e in desk_events),
                  (desk_calls, desk_events))
            check("Desktop driver stamps epoch-ms ts on started and done events",
                  any(e.get("event") == "started" and isinstance(e.get("ts"), int) and e["ts"] > 1_000_000_000_000 for e in desk_events)
                  and any(e.get("event") == "done" and isinstance(e.get("ts"), int) and e["ts"] > 1_000_000_000_000 for e in desk_events),
                  desk_events)

            # Desktop step mapping: activity, target, ts, and browser MCP / browser.py recognition
            ev_bp = agchat._step_to_event({
                "type": "CORTEX_STEP_TYPE_MCP_TOOL",
                "status": "CORTEX_STEP_STATUS_DONE",
                "mcpTool": {"toolName": "browser_page", "arguments": {"action": "tree"}},
            }, None)
            ev_ba = agchat._step_to_event({
                "type": "CORTEX_STEP_TYPE_MCP_TOOL",
                "status": "CORTEX_STEP_STATUS_DONE",
                "mcpTool": {"toolName": "browser_act", "arguments": {"action": "click", "label": "Submit"}},
            }, None)
            ev_cmd_page = agchat._step_to_event({
                "type": "CORTEX_STEP_TYPE_RUN_COMMAND",
                "status": "CORTEX_STEP_STATUS_DONE",
                "runCommand": {"commandLine": "python3 browser.py page --console"},
            }, None)
            ev_cmd_act = agchat._step_to_event({
                "type": "CORTEX_STEP_TYPE_RUN_COMMAND",
                "status": "CORTEX_STEP_STATUS_DONE",
                "runCommand": {"commandLine": 'python3 browser.py act click "Submit"'},
            }, None)
            ev_read = agchat._step_to_event({
                "type": "CORTEX_STEP_TYPE_VIEW_FILE",
                "status": "CORTEX_STEP_STATUS_DONE",
                "viewFile": {"absolutePath": "/repo/browser.py"},
            }, None)
            ev_web = agchat._step_to_event({
                "type": "CORTEX_STEP_TYPE_SEARCH_WEB",
                "status": "CORTEX_STEP_STATUS_RUNNING",
                "searchWeb": {"query": "antigravity css"},
            }, None)
            check("agchat._step_to_event emits activity, target, and ts (including browser_page/act & browser.py)",
                  isinstance(ev_bp, dict) and ev_bp.get("activity") == "page_read" and ev_bp.get("target") == "tree" and isinstance(ev_bp.get("ts"), int)
                  and isinstance(ev_ba, dict) and ev_ba.get("activity") == "page_act" and ev_ba.get("target") == "click Submit" and isinstance(ev_ba.get("ts"), int)
                  and isinstance(ev_cmd_page, dict) and ev_cmd_page.get("activity") == "page_read" and ev_cmd_page.get("target") == "console"
                  and isinstance(ev_cmd_act, dict) and ev_cmd_act.get("activity") == "page_act" and ev_cmd_act.get("target") == "click Submit"
                  and isinstance(ev_read, dict) and ev_read.get("activity") == "read" and ev_read.get("target") == "browser.py"
                  and isinstance(ev_web, dict) and ev_web.get("activity") == "web" and ev_web.get("target") == "antigravity css",
                  (ev_bp, ev_ba, ev_cmd_page, ev_cmd_act, ev_read, ev_web))

            # Unknown model reports error cleanly instead of passing bogus model id
            bad_events: list[dict] = []
            bad_done = threading.Event()
            cm_desk.send(
                {"text": "Hi", "workspace": SP, "model": "no-such-model-xyz", "via": "desktop"},
                {"id": "b1", "name": "Chrome", "where": "local"},
                lambda e: (bad_events.append(e), bad_done.set() if e.get("event") in ("error", "done") else None),
            )
            bad_done.wait(timeout=5.0)
            check("Desktop driver emits error on unknown model from pick()",
                  any(e.get("event") == "error" and "unknown model" in str(e.get("message") or "").lower()
                      for e in bad_events),
                  bad_events)
        finally:
            agchat.load_delegate = orig_load_delegate  # type: ignore[assignment]

        # CLI driver: exercises tests/probe/fake_agy.py (accept-edits, resolved model, resume, stdin, denied_actions, error)
        fake_agy = os.path.abspath(os.path.join(PLUGIN, "..", "tests", "probe", "fake_agy.py"))
        if os.path.isfile(fake_agy):
            agy_log = os.path.join(SP, "fake_agy_chat.jsonl")
            agy_state = os.path.join(SP, "fake_agy_state")
            agy_ws = os.path.join(SP, "agy_ws")
            os.makedirs(agy_ws, exist_ok=True)
            saved_env = {k: os.environ.get(k) for k in ("FAKE_AGY_LOG", "FAKE_AGY_STATE", "AGP_AGY_STDIN")}
            os.environ["FAKE_AGY_LOG"] = agy_log
            os.environ["FAKE_AGY_STATE"] = agy_state
            os.environ.pop("AGP_AGY_STDIN", None)
            agchat.set_test_projects([{"id": "proj-agy-ws", "name": "AgyWS", "roots": [agy_ws]}])
            try:
                cm_cli = agchat.ChatManager(
                    antigravity_fn=lambda: {
                        "desktop": {"running": False, "version": ""},
                        "cli": {"installed": True, "path": fake_agy, "version": "1.5.18"},
                        "default": "cli",
                    },
                    chats_path=os.path.join(SP, "chats-cli.json"),
                )
                cli_meta = cm_cli.meta()
                check("CLI meta() loads models from agy models with resolved tiers",
                      any(m.get("id") == "gemini-4-hydrogen-medium" and bool(m.get("tier"))
                          for m in cli_meta.get("models") or []),
                      cli_meta.get("models"))

                def _run_cli_turn(text: str, thread: str | None = None, model: str = "standard") -> tuple[str, list[dict]]:
                    evs: list[dict] = []
                    done_ev = threading.Event()
                    tid_out = cm_cli.send(
                        {"thread": thread, "text": text, "workspace": agy_ws, "model": model, "via": "cli"},
                        {"id": "b1", "name": "Chrome", "where": "local"},
                        lambda e: (evs.append(e), done_ev.set() if e.get("event") in ("done", "error") else None),
                    )
                    done_ev.wait(timeout=15.0)
                    return tid_out, evs

                # Turn 1: normal success + tool steps + safe flags
                cli_tid, evs1 = _run_cli_turn("Hello CLI test")
                with open(agy_log, encoding="utf-8") as lf:
                    calls = [json.loads(ln) for ln in lf if ln.strip()]
                c1 = calls[-1] if calls else {}
                argv1 = c1.get("argv") or []
                cid1 = next((e.get("conversation_id") for e in evs1 if e.get("event") == "started"), "")
                check("CLI driver uses --mode accept-edits, resolved model id, no forbidden flags, no DELEGATED_MARK",
                      "--mode" in argv1 and "accept-edits" in argv1
                      and "--dangerously-skip-permissions" not in argv1 and "--settings" not in argv1
                      and "--model" in argv1 and "gemini-4-hydrogen-medium" in argv1
                      and conv_mod.DELEGATED_MARK not in str(c1.get("prompt") or ""),
                      c1)
                check("CLI driver parses tool steps (command + file) and emits started -> steps -> message -> done",
                      bool(cid1)
                      and any(e.get("event") == "step" and e.get("kind") == "command"
                              and e.get("activity") == "command" and isinstance(e.get("ts"), int)
                              and "unittest" in str(e.get("summary") or "") for e in evs1)
                      and any(e.get("event") == "step" and e.get("kind") == "edit"
                              and e.get("activity") == "edit" and e.get("target") == "hello.txt"
                              and isinstance(e.get("ts"), int)
                              and "hello.txt" in str(e.get("summary") or "") for e in evs1)
                      and any(e.get("event") == "started" and isinstance(e.get("ts"), int) for e in evs1)
                      and any(e.get("event") == "message" and e.get("final") is True for e in evs1)
                      and any(e.get("event") == "done" and isinstance(e.get("ts"), int) for e in evs1),
                      evs1)

                # Turn 2: follow-up resumes with --conversation <cid>
                _, evs2 = _run_cli_turn("Follow up turn", thread=cli_tid)
                with open(agy_log, encoding="utf-8") as lf:
                    calls = [json.loads(ln) for ln in lf if ln.strip()]
                argv2 = (calls[-1].get("argv") or []) if calls else []
                check("CLI follow-up passes --conversation <cid> from first turn",
                      "--conversation" in argv2 and cid1 in argv2
                      and any(e.get("event") == "done" for e in evs2),
                      (argv2, evs2))

                # Stdin mode (Windows .cmd/.bat & long prompts)
                os.environ["AGP_AGY_STDIN"] = "1"
                try:
                    _, evs_stdin = _run_cli_turn("Hello via stdin")
                finally:
                    os.environ.pop("AGP_AGY_STDIN", None)
                with open(agy_log, encoding="utf-8") as lf:
                    calls = [json.loads(ln) for ln in lf if ln.strip()]
                c_stdin = calls[-1] if calls else {}
                argv_stdin = c_stdin.get("argv") or []
                check("CLI stdin mode uses --input-format stream-json without -p and delivers prompt",
                      "--input-format" in argv_stdin and "-p" not in argv_stdin
                      and c_stdin.get("prompt") == "Hello via stdin"
                      and any(e.get("event") == "done" for e in evs_stdin),
                      (c_stdin, evs_stdin))

                # Denied action -> approval event with denied_actions
                _, evs_den = _run_cli_turn("SCENARIO_DENIED")
                check("CLI denied tool / denied_actions emits approval event and records denied_actions",
                      any(e.get("event") == "approval" and e.get("denied_actions") for e in evs_den)
                      and any(e.get("event") == "done" and e.get("denied_actions") for e in evs_den),
                      evs_den)

                # Error scenario -> error event
                _, evs_err = _run_cli_turn("SCENARIO_ERROR")
                check("CLI error result emits error event",
                      any(e.get("event") == "error" and "stream broke off" in str(e.get("message") or "")
                          for e in evs_err),
                      evs_err)
            finally:
                agchat.set_test_projects(None)
                for k, v in saved_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

finally:
    hub.stop_monitor()
    for ext in (ext_local, ext_remote, ext_remote2):
        if ext is not None:
            ext.stop()
    srv.shutdown()
    srv.server_close()
    hub.remove_hub_json()
    os.environ.pop("AGP_BROWSER_TEST_SEAM", None)

# --------------------------------------------------------------------------- Detached hub lifecycle on this OS

# Configure ephemeral port 0 in settings.json so detached hub never collides with 8765
# settings.json with only some browserHub keys (written by hand or by another tool) still gives every setting
_settings_path = B.SETTINGS_PATH
_saved_settings = open(_settings_path, encoding="utf-8").read() if os.path.isfile(_settings_path) else None
os.makedirs(os.path.dirname(_settings_path), exist_ok=True)
with open(_settings_path, "w", encoding="utf-8") as fh:
    json.dump({"browserHub": {"port": 0}}, fh)
try:
    _partial = B.hub_settings()
    check("hub_settings: a browserHub without some keys keeps their defaults (no KeyError)",
          _partial.get("port") == 0 and _partial.get("default") == B.DEFAULT_HUB_SETTINGS.get("default")
          and _partial.get("lan") == B.DEFAULT_HUB_SETTINGS.get("lan"), _partial)
except Exception as e:  # noqa: BLE001 — the crash itself is what this check is about
    check("hub_settings: a browserHub without some keys keeps their defaults (no KeyError)", False, repr(e))
finally:
    if _saved_settings is None:
        os.remove(_settings_path)
    else:
        with open(_settings_path, "w", encoding="utf-8") as fh:
            fh.write(_saved_settings)

B.save_hub_settings(port=0, lan=False)
detached_pid = 0
try:
    rc, out, err = run_cli("hub", "status")
    check("hub status reports not running before start", rc == 0 and "not running" in out.lower(), (rc, out, err))

    rc, out, err = run_cli("hub", "start", "--json")
    st_start = json.loads(out) if out.strip() else {}
    detached_pid = int(st_start.get("pid") or 0)
    check("hub start launches detached hub and writes hub.json",
          rc == 0 and st_start.get("ok") and detached_pid > 0 and pid_alive(detached_pid), (rc, out, err))
    if not st_start.get("ok"):  # the hub's own log says where it stopped (a stack dump when its start hangs)
        try:
            with open(B.HUB_LOG, encoding="utf-8", errors="replace") as fh:
                print("  hub.log:\n    " + "\n    ".join(fh.read().splitlines()[-80:]))
        except OSError as e:
            print(f"  hub.log: {e}")

    rc, out, err = run_cli("hub", "status", "--json")
    st_stat = json.loads(out) if out.strip() else {}
    check("hub status sees running detached hub",
          rc == 0 and st_stat.get("running") and st_stat.get("pid") == detached_pid, (rc, out, err))

    rc, out, err = run_cli("ensure", "--json")
    st_ens = json.loads(out) if out.strip() else {}
    check("ensure is idempotent and keeps same detached hub pid",
          rc == 0 and st_ens.get("ok") and st_ens.get("pid") == detached_pid, (rc, out, err))

    # Repeated `hub run` on the occupied port must exit 0 with a note and leave the running hub intact
    busy_port = int(st_start["port"])
    rc_dup, out_dup, err_dup = run_cli("hub", "run", "--port", str(busy_port), timeout=10.0)
    st_after = B.hub_status_live()
    check("repeated hub run on occupied port exits 0 with a note and keeps running hub alive",
          rc_dup == 0 and ("already" in (out_dup + err_dup).lower())
          and st_after is not None and st_after.get("pid") == detached_pid,
          (rc_dup, out_dup, err_dup, st_after))

    # Non-hub process holding a port: `hub run` also exits 0 with a note
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    blocker_port = blocker.getsockname()[1]
    try:
        rc_blk, out_blk, err_blk = run_cli("hub", "run", "--port", str(blocker_port), timeout=10.0)
        check("hub run exits 0 with a note when another process holds the port",
              rc_blk == 0 and ("already" in (out_blk + err_blk).lower()), (rc_blk, out_blk, err_blk))
    finally:
        blocker.close()

    # `hub run --standby` (Antigravity Desktop's sidecar, restart policy «always»): another hub serves the port →
    # it waits instead of exiting (exiting made Antigravity start it again and again) and takes over when that hub
    # is gone; a plugin update meanwhile → it exits, so Antigravity starts the new code
    def log_text() -> str:
        try:
            with open(B.HUB_LOG, encoding="utf-8", errors="replace") as fh:
                return fh.read()
        except OSError:
            return ""

    def wait_until(cond, secs: float) -> bool:
        end = time.time() + secs
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.2)
        return bool(cond())

    standby = subprocess.Popen([sys.executable, SCRIPT, "hub", "run", "--port", str(busy_port), "--standby"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        waited = wait_until(lambda: f"hub standby pid={standby.pid}" in log_text(), 10.0)
        time.sleep(1.0)
        check("hub run --standby on a served port waits (doesn't exit) and says so in hub.log",
              waited and standby.poll() is None and B.hub_status_live().get("pid") == detached_pid,
              (standby.poll(), log_text()[-600:]))
        check("… and a wait isn't a start that hangs: no thread stacks in hub.log",
              "Thread 0x" not in log_text() and "Current thread" not in log_text(), log_text()[-600:])
        asked = log_text().count('"GET /api/status')
        time.sleep(3 * B.STANDBY_POLL + 0.5)
        asked = log_text().count('"GET /api/status') - asked
        check("… and while the serving hub's process runs it doesn't ask it over HTTP every poll (a line in hub.log "
              "each)", asked == 0 and standby.poll() is None, (asked, standby.poll()))
        run_cli("hub", "stop", "--json")
        took = wait_until(lambda: (B.hub_status_live(timeout=0.5) or {}).get("pid") == standby.pid, 12.0)
        check("… and takes over the port when the serving hub stops",
              took and standby.poll() is None, (standby.poll(), B.hub_status_live(), log_text()[-600:]))
        run_cli("hub", "stop", "--json")
        check("… and stops like any hub", wait_until(lambda: standby.poll() is not None, 10.0), standby.poll())
    finally:
        if standby.poll() is None:
            standby.kill()
    rc, out, err = run_cli("hub", "start", "--port", str(busy_port), "--json")
    detached_pid = int((json.loads(out) if out.strip() else {}).get("pid") or 0)
    plug_copy = os.path.join(SP, "plugin-copy")
    shutil.copytree(PLUGIN, plug_copy, ignore=shutil.ignore_patterns("__pycache__"))
    copy_script = os.path.join(plug_copy, "skills", "browser", "scripts", "browser.py")
    standby2 = subprocess.Popen([sys.executable, copy_script, "hub", "run", "--port", str(busy_port), "--standby"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_until(lambda: f"hub standby pid={standby2.pid}" in log_text(), 10.0)
        pj = os.path.join(plug_copy, "plugin.json")
        with open(pj, encoding="utf-8") as fh:
            meta = json.load(fh)
        meta["version"] = meta["version"] + ".1"
        with open(pj, "w", encoding="utf-8") as fh:
            json.dump(meta, fh)
        gone = wait_until(lambda: standby2.poll() is not None, 10.0)
        check("a standby hub exits when the plugin is updated under it (Antigravity starts the new code)",
              gone and "the plugin was updated" in log_text()
              and (B.hub_status_live() or {}).get("pid") == detached_pid, (standby2.poll(), log_text()[-600:]))
    finally:
        if standby2.poll() is None:
            standby2.kill()

    # right after the hub starts, a call waits for the paired Chrome on this computer (its extension reconnects on a
    # 30 s alarm) instead of answering «no browser»; later, or with no such browser, it doesn't wait
    gh = B.BrowserHub(bind="127.0.0.1", port=0, lan=False)
    gh.paired = {"b1": {"id": "b1", "name": "Chrome", "last_ip": "127.0.0.1"}}
    gh.sessions = {}
    gh.started = time.time()
    threading.Timer(0.4, lambda: gh.sessions.__setitem__("s1", object())).start()
    t0 = time.time()
    came = gh.wait_for_local_browser(5.0)
    waited_for = time.time() - t0
    gh.sessions = {}
    gh.started = time.time() - 100
    t0 = time.time()
    later = gh.wait_for_local_browser(5.0)
    took_later = time.time() - t0
    gh.started = time.time()
    gh.paired = {"b2": {"id": "b2", "name": "Laptop", "last_ip": "192.168.1.23"}}
    t0 = time.time()
    lan_only = gh.wait_for_local_browser(5.0)
    took_lan = time.time() - t0  # no wait, only the lookup of this computer's addresses (≈ 0.5 s on CI's macOS)
    check("a hub that just started waits for the paired local Chrome; later (at once), or with only a LAN browser "
          "(no wait), it doesn't",
          came and 0.3 <= waited_for < 3.0 and later is False and took_later < 0.1
          and lan_only is False and took_lan < 3.0, (came, waited_for, later, took_later, lan_only, took_lan))

    rc, out, err = run_cli("pair")
    check("pair prints 6-digit code and local address + lan hint when LAN off",
          rc == 0 and "Pairing code:" in out and "127.0.0.1:" in out and "browser.py lan on" in out, (rc, out, err))

    rc, out, err = run_cli("hub", "stop", "--json")
    st_stop = json.loads(out) if out.strip() else {}
    time.sleep(0.3)
    check("hub stop terminates detached hub cleanly",
          rc == 0 and st_stop.get("stopped") and not pid_alive(detached_pid) and not os.path.exists(B.HUB_JSON),
          (rc, out, err, pid_alive(detached_pid)))

    # ensure starts the hub when stopped
    rc, out, err = run_cli("ensure", "--json")
    st_ens2 = json.loads(out) if out.strip() else {}
    detached_pid = int(st_ens2.get("pid") or 0)
    check("ensure starts detached hub when none is running",
          rc == 0 and st_ens2.get("ok") and detached_pid > 0 and pid_alive(detached_pid), (rc, out, err))
finally:
    B.stop_hub()
    time.sleep(0.2)
    if detached_pid > 0 and pid_alive(detached_pid):
        compat.kill_tree(detached_pid)

check("no hub process left running after tests",
      not os.path.exists(B.HUB_JSON) and (detached_pid == 0 or not pid_alive(detached_pid)),
      (os.path.exists(B.HUB_JSON), detached_pid))

# --------------------------------------------------------------------------- Permanent extension folder & `extension` CLI + welcome extension_version
plugin_ext_ver = json.loads(open(os.path.join(B.EXT_DIR, "manifest.json"), encoding="utf-8").read()).get("version")
shutil.rmtree(B.PERM_EXT_DIR, ignore_errors=True)
rc_ext, out_ext, err_ext = run_cli("extension", "--json")
ext_info = json.loads(out_ext) if out_ext.strip() else {}
check("browser.py extension --json syncs permanent folder and reports path + version",
      rc_ext == 0 and ext_info.get("ok") is True
      and os.path.abspath(ext_info.get("path") or "") == os.path.abspath(B.PERM_EXT_DIR)
      and ext_info.get("version") == plugin_ext_ver
      and ext_info.get("synced") is True
      and os.path.isfile(os.path.join(B.PERM_EXT_DIR, "manifest.json")),
      (rc_ext, out_ext, err_ext))

rc_ext_txt, out_ext_txt, err_ext_txt = run_cli("extension")
check("browser.py extension prints the permanent path, Load unpacked once, and that it then updates itself",
      rc_ext_txt == 0 and B.PERM_EXT_DIR in out_ext_txt and "Load unpacked" in out_ext_txt and "reloads itself when idle" in out_ext_txt,
      (rc_ext_txt, out_ext_txt, err_ext_txt))

# Older permanent folder gets re-synced by `browser.py extension`
with open(os.path.join(B.PERM_EXT_DIR, "manifest.json"), "w", encoding="utf-8") as f:
    f.write('{"manifest_version": 3, "version": "0.1.0"}\n')
rc_ext2, out_ext2, _ = run_cli("extension", "--json")
ext_info2 = json.loads(out_ext2) if out_ext2.strip() else {}
check("browser.py extension refreshes permanent folder when older than plugin copy",
      rc_ext2 == 0 and ext_info2.get("synced") is True and ext_info2.get("version") == plugin_ext_ver,
      ext_info2)

# Verify welcome carries extension_version and GET / shows the permanent folder
hub_v = B.BrowserHub(bind="127.0.0.1", port=0, lan=False)
srv_v = B.HubHTTPServer(("127.0.0.1", 0), hub_v)
hub_v.port = int(srv_v.server_address[1])
hub_v.server = srv_v
srv_v_thread = threading.Thread(target=srv_v.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
srv_v_thread.start()
try:
    st_home, _, body_home = http_req(hub_v.port, "GET", "/")
    check("GET / shows the permanent extension folder path",
          st_home == 200 and B.PERM_EXT_DIR in body_home.decode("utf-8", errors="replace"),
          (st_home, B.PERM_EXT_DIR))
    _, _, pc_body = http_req(hub_v.port, "POST", "/api/pair-code", body={}, headers={"X-AGP-Token": hub_v.api_token})
    pcode = json.loads(pc_body)["code"]
    _, _, pr_body = http_req(hub_v.port, "POST", "/pair", body={"code": pcode, "browser_id": "ext-ver-1", "name": "VerChrome"})
    ptok = json.loads(pr_body)["token"]
    ev_ext = FakeExtension(hub_v.port, token=ptok, browser_id="ext-ver-1", name="VerChrome", handler=lambda _cmd: {"ok": True})
    try:
        w_ver = ev_ext.start()
        check("WS welcome carries extension_version from permanent folder manifest",
              isinstance(w_ver, dict) and w_ver.get("extension_version") == plugin_ext_ver,
              w_ver)
    finally:
        ev_ext.stop()
finally:
    srv_v.shutdown()
    srv_v.server_close()
    srv_v_thread.join(timeout=2.0)

# --------------------------------------------------------------------------- no_browser hints (local install / local offline / LAN)
hub_hint = B.BrowserHub(bind="127.0.0.1", port=8765, lan=False)
hub_hint.paired = {}
hub_hint.sessions = {}
_, code_empty, msg_empty = hub_hint.resolve_browser(None)
check("no_browser without paired browsers instructs Load unpacked from permanent folder",
      code_empty == "no_browser" and "chrome://extensions" in msg_empty
      and "Load unpacked" in msg_empty and B.PERM_EXT_DIR in msg_empty and "browser.py pair" in msg_empty,
      (code_empty, msg_empty))

hub_hint.paired = {"b1": {"id": "b1", "name": "Remote", "last_ip": "192.0.2.50"}}
_, code_rem_only, msg_rem_only = hub_hint.resolve_browser(None)
check("no_browser with only remote paired still instructs Load unpacked for local Chrome",
      code_rem_only == "no_browser" and "Load unpacked" in msg_rem_only and B.PERM_EXT_DIR in msg_rem_only,
      (code_rem_only, msg_rem_only))

hub_hint.paired = {"b1": {"id": "b1", "name": "LocalChrome", "last_ip": "127.0.0.1"}}
_, code_loc_off, msg_loc_off = hub_hint.resolve_browser(None)
check("no_browser with local paired offline asks to open Chrome (~30 s)",
      code_loc_off == "no_browser" and "Open Chrome" in msg_loc_off and "~30 s" in msg_loc_off
      and "Load unpacked" not in msg_loc_off,
      (code_loc_off, msg_loc_off))

hub_hint.lan = True
hub_hint.sessions = {
    "b1": B.BrowserSession("ext-1", "b1", "LocalChrome", "local", "127.0.0.1", "127.0.0.1", "", "", "", None),  # type: ignore[arg-type]
}
_, code_no_rem, msg_no_rem = hub_hint.resolve_browser("remote")
check("no_browser for remote selector points to browser.py pair",
      code_no_rem == "no_browser" and "No remote browser connected" in msg_no_rem
      and "browser.py pair" in msg_no_rem and "Load unpacked" not in msg_no_rem,
      (code_no_rem, msg_no_rem))

hub_hint.paired = {"b2": {"id": "b2", "name": "RemoteChrome", "last_ip": "192.0.2.50"}}
hub_hint.sessions = {
    "b2": B.BrowserSession("ext-2", "b2", "RemoteChrome", "remote", "192.0.2.50", "192.0.2.1", "", "", "", None),  # type: ignore[arg-type]
}
_, code_no_loc, msg_no_loc = hub_hint.resolve_browser("local")
check("no_browser for local selector when only remote connected instructs Load unpacked",
      code_no_loc == "no_browser" and "No local browser connected" in msg_no_loc
      and B.PERM_EXT_DIR in msg_no_loc,
      (code_no_loc, msg_no_loc))

# --------------------------------------------------------------------------- SessionStart browser_section() autostart
import session_start  # noqa: E402
saved_no_ensure = os.environ.pop("AGP_BROWSER_NO_ENSURE", None)
if os.path.exists(B.PAIRED_JSON):
    os.remove(B.PAIRED_JSON)
spawned_cmds: list[list[str]] = []
orig_popen = session_start.subprocess.Popen
try:
    def _fake_popen(cmd, **kw):
        spawned_cmds.append(list(cmd))
        return None
    session_start.subprocess.Popen = _fake_popen  # type: ignore[assignment]
    lines_empty = session_start.browser_section()
    check("SessionStart browser_section spawns browser.py ensure even without paired.json",
          lines_empty == [] and len(spawned_cmds) == 1
          and spawned_cmds[0][-1] == "ensure" and spawned_cmds[0][-2].endswith("browser.py"),
          (lines_empty, spawned_cmds))
finally:
    session_start.subprocess.Popen = orig_popen
    if saved_no_ensure is not None:
        os.environ["AGP_BROWSER_NO_ENSURE"] = saved_no_ensure

print("ALL OK" if ok else "FAILURES")
sys.exit(0 if ok else 1)
