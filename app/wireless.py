"""Multi-device wireless display and remote server with capability tokens."""
from __future__ import annotations

import asyncio
import json
import secrets
import time
from dataclasses import dataclass, field

import segno
from websockets.asyncio.server import Server, serve
from websockets.exceptions import ConnectionClosed

from . import paths
from .keepawake import KeepAwake
from .network import find_free_port, list_private_ipv4

PREFERRED_LAN_PORT = 8770
MAX_CONNECTIONS = 12
MAX_PRE_AUTH_CONNECTIONS = 12
MAX_PRE_AUTH_PER_IP = 3
PRE_AUTH_MAX_BYTES = 384
AUTH_TIMEOUT_SECONDS = 5.0
REMOTE_MAX_BYTES = 512 * 1024
REMOTE_MAX_SCRIPT_CHARS = 250_000
MAX_REQUEST_ID_LEN = 64
FAIL_WINDOW_SECONDS = 60.0
FAIL_THRESHOLD = 5
FAIL_COOLDOWN_SECONDS = 30.0
MAX_THROTTLED_IPS = 1024
SEND_TIMEOUT_SECONDS = 15.0
OLD_SERVER_CLOSE_TIMEOUT = 3.0

VALID_REMOTE_ACTIONS = frozenset({
    "ping",
    "load",
    "send",
    "confirm",
    "cancel",
    "mic_stop",
    "focus",
    "mirror",
    "vertical",
    "size_up",
    "size_down",
    "para_up",
    "para_down",
    "up",
    "down",
    "restart",
    "bottom",
    "pause",
    "resume",
    "auto_toggle",
    "wpm_up",
    "wpm_down",
    "read_all",
    "width_lens",
    "width_studio",
    "width_wide",
})

LAN_STATIC_FILES: dict[str, tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/pace.js": ("pace.js", "text/javascript; charset=utf-8"),
    "/nosleep.mp4": ("nosleep.mp4", "video/mp4"),
}


@dataclass
class ViewerSession:
    id: str
    role: str  # "display" or "remote"
    ip: str
    ua: str
    connected_at: int
    ws: object
    last_script_version: int | None = None
    pending_state: dict | None = None
    wake_event: asyncio.Event = field(default_factory=asyncio.Event)
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    writer_task: asyncio.Task | None = None

    def to_public_dict(self) -> dict:
        return {
            "id": self.id,
            "role": self.role,
            "ip": self.ip,
            "ua": self.ua,
            "connectedAt": self.connected_at,
        }


class _AuthThrottle:
    """Bounded per-IP failed-authentication cooldown tracker with expiry pruning."""

    def __init__(self) -> None:
        self._failures: dict[str, list[float]] = {}
        self._blocked_until: dict[str, float] = {}

    def _prune(self, now: float) -> None:
        cutoff = now - FAIL_WINDOW_SECONDS
        expired_blocks = [ip for ip, until in self._blocked_until.items() if now >= until]
        for ip in expired_blocks:
            del self._blocked_until[ip]

        stale_failures: list[str] = []
        for ip, hist in self._failures.items():
            recent = [t for t in hist if t >= cutoff]
            if recent:
                self._failures[ip] = recent
            else:
                stale_failures.append(ip)
        for ip in stale_failures:
            del self._failures[ip]

        # Enforce hard bounds so rotating IPs cannot grow memory unbounded.
        while len(self._blocked_until) > MAX_THROTTLED_IPS:
            oldest_ip = next(iter(self._blocked_until))
            del self._blocked_until[oldest_ip]
        while len(self._failures) > MAX_THROTTLED_IPS:
            oldest_ip = next(iter(self._failures))
            del self._failures[oldest_ip]

    def is_blocked(self, ip: str) -> bool:
        now = time.monotonic()
        until = self._blocked_until.get(ip, 0.0)
        if now < until:
            return True
        if ip in self._blocked_until:
            del self._blocked_until[ip]
        return False

    def record_failure(self, ip: str) -> None:
        now = time.monotonic()
        self._prune(now)
        cutoff = now - FAIL_WINDOW_SECONDS
        hist = [t for t in self._failures.get(ip, []) if t >= cutoff]
        hist.append(now)
        self._failures[ip] = hist
        if len(hist) >= FAIL_THRESHOLD:
            self._blocked_until[ip] = now + FAIL_COOLDOWN_SECONDS
            self._failures.pop(ip, None)
        while len(self._blocked_until) > MAX_THROTTLED_IPS:
            del self._blocked_until[next(iter(self._blocked_until))]
        while len(self._failures) > MAX_THROTTLED_IPS:
            del self._failures[next(iter(self._failures))]

    def clear(self, ip: str) -> None:
        self._failures.pop(ip, None)
        self._blocked_until.pop(ip, None)


def _sanitize_ua(raw: object) -> str:
    text = str(raw or "")
    cleaned = "".join(ch for ch in text if 32 <= ord(ch) <= 126 or ord(ch) >= 160)
    return cleaned[:80]


def _client_ip(ws) -> str:
    addr = getattr(ws, "remote_address", None)
    if isinstance(addr, (tuple, list)) and addr:
        return str(addr[0])
    return "unknown"


def _frame_byte_len(data: str | bytes) -> int:
    return len(data.encode("utf-8")) if isinstance(data, str) else len(data)


async def _send_json_safe(ws, payload: dict, lock: asyncio.Lock | None = None) -> bool:
    text = json.dumps(payload)
    try:
        if lock is not None:
            async with lock:
                await asyncio.wait_for(ws.send(text), timeout=SEND_TIMEOUT_SECONDS)
        else:
            await asyncio.wait_for(ws.send(text), timeout=SEND_TIMEOUT_SECONDS)
        return True
    except (ConnectionClosed, TimeoutError, OSError):
        return False


def _make_qr_data_uri(url: str) -> str:
    return segno.make(url).png_data_uri(scale=8)


async def share(host) -> None:
    """Manage a multi-device wireless Display/Remote session for a host ``/cast`` socket."""
    # Deferred import avoids circular import with server.py.
    from .server import _header_matches, _request_path, build_csp, inject_config, make_response

    host_lock = asyncio.Lock()

    async def emit(payload: dict) -> None:
        await _send_json_safe(host, payload, lock=host_lock)

    ips = await asyncio.to_thread(list_private_ipv4)
    if not ips:
        await emit({
            "type": "error",
            "error": "Connect this PC to a private Wi-Fi or Ethernet network.",
        })
        return

    pub = paths.public_dir()
    current_ip = ips[0]["ip"]
    try:
        current_port = find_free_port(current_ip, preferred=PREFERRED_LAN_PORT, attempts=10)
    except OSError as exc:
        await emit({"type": "error", "error": f"Could not bind wireless port on {current_ip}: {exc}"})
        return
    display_token = secrets.token_urlsafe(24)
    remote_token = secrets.token_urlsafe(24)

    viewers: dict[str, ViewerSession] = {}
    pre_auth_sockets: set[object] = set()
    pre_auth_by_ip: dict[str, int] = {}
    throttle = _AuthThrottle()

    latest_state: dict | None = None
    latest_script: str | None = None

    def current_address() -> str:
        return f"{current_ip}:{current_port}"

    def build_session_payload() -> dict:
        address = current_address()
        display_url = f"http://{address}/#display:{display_token}"
        remote_url = f"http://{address}/#remote:{remote_token}"
        return {
            "type": "session",
            "ip": current_ip,
            "ips": ips,
            "port": current_port,
            "displayUrl": display_url,
            "displayQr": _make_qr_data_uri(display_url),
            "remoteUrl": remote_url,
            "remoteQr": _make_qr_data_uri(remote_url),
        }

    async def emit_devices() -> None:
        devices = [v.to_public_dict() for v in viewers.values()]
        await emit({"type": "devices", "devices": devices})

    def enqueue_state(viewer: ViewerSession, state: dict) -> None:
        # 1-slot mailbox: always keep only the latest snapshot so slow devices never block.
        viewer.pending_state = state
        viewer.wake_event.set()

    async def viewer_writer(viewer: ViewerSession) -> None:
        try:
            while True:
                await viewer.wake_event.wait()
                viewer.wake_event.clear()
                state = viewer.pending_state
                if state is None:
                    continue
                viewer.pending_state = None

                payload = dict(state)
                sv = payload.get("scriptVersion")
                # Guarantee full script on first send or whenever scriptVersion changed
                # (including when an earlier update was superseded in the 1-slot mailbox).
                if viewer.last_script_version is None or sv != viewer.last_script_version:
                    if payload.get("script") is None and latest_script is not None:
                        payload["script"] = latest_script

                ok = await _send_json_safe(viewer.ws, payload, lock=viewer.send_lock)
                if not ok:
                    try:
                        await viewer.ws.close(1011, "Send failed")
                    except (ConnectionClosed, OSError):
                        pass
                    return
                viewer.last_script_version = sv
        except asyncio.CancelledError:
            return

    def make_route(bound: dict):
        def route(conn, req):
            expected_address = bound["address"]
            expected_origin = bound["origin"]
            bind_port = bound["port"]
            if not _header_matches(req.headers.get("Host"), expected_address):
                return make_response(403, "Forbidden", "Invalid host")
            method = str(getattr(req, "method", "GET") or "GET").upper()
            req_path = _request_path(req.path)
            if req_path == "/watch":
                if method != "GET":
                    return make_response(405, "Method Not Allowed", "Method not allowed", extra_headers={"Allow": "GET"})
                if not _header_matches(req.headers.get("Origin"), expected_origin):
                    return make_response(403, "Forbidden", "Invalid origin")
                return None
            if method not in ("GET", "HEAD"):
                return make_response(405, "Method Not Allowed", "Method not allowed", extra_headers={"Allow": "GET, HEAD"})
            head_only = method == "HEAD"
            # Explicitly block /voice, /cast, /aliases, and anything outside the minimal LAN allowlist.
            entry = LAN_STATIC_FILES.get(req_path)
            if not entry:
                return make_response(404, "Not Found", "Missing", head_only=head_only)
            filename, content_type = entry
            file_path = pub / filename
            if not file_path.is_file():
                return make_response(404, "Not Found", "Missing", head_only=head_only)
            extra = {
                "Referrer-Policy": "no-referrer",
                "Permissions-Policy": "microphone=(), camera=(), geolocation=()",
            }
            if req_path == "/":
                html = file_path.read_text(encoding="utf-8")
                html, digest = inject_config(html, {"mode": "lan", "port": bind_port})
                extra["Content-Security-Policy"] = build_csp(expected_address, digest)
                return make_response(200, "OK", html, content_type=content_type, extra_headers=extra, head_only=head_only)
            if content_type.startswith("text/"):
                body: bytes | str = file_path.read_text(encoding="utf-8")
            else:
                body = file_path.read_bytes()
            extra["Content-Security-Policy"] = build_csp(expected_address)
            return make_response(200, "OK", body, content_type=content_type, extra_headers=extra, head_only=head_only)

        return route

    async def handle_viewer(ws) -> None:
        ip = _client_ip(ws)
        if throttle.is_blocked(ip):
            try:
                await ws.close(1008, "Too many failed attempts")
            except (ConnectionClosed, OSError):
                pass
            return

        if len(viewers) >= MAX_CONNECTIONS:
            try:
                await ws.close(1013, "Too many connections")
            except (ConnectionClosed, OSError):
                pass
            return

        # Track pre-auth handshakes separately so idle sockets cannot starve authenticated devices.
        if len(pre_auth_sockets) >= MAX_PRE_AUTH_CONNECTIONS or pre_auth_by_ip.get(ip, 0) >= MAX_PRE_AUTH_PER_IP:
            try:
                await ws.close(1013, "Too many pending connections")
            except (ConnectionClosed, OSError):
                pass
            return

        pre_auth_sockets.add(ws)
        pre_auth_by_ip[ip] = pre_auth_by_ip.get(ip, 0) + 1
        in_pre_auth = True

        def release_pre_auth() -> None:
            nonlocal in_pre_auth
            if not in_pre_auth:
                return
            in_pre_auth = False
            pre_auth_sockets.discard(ws)
            remaining = pre_auth_by_ip.get(ip, 1) - 1
            if remaining <= 0:
                pre_auth_by_ip.pop(ip, None)
            else:
                pre_auth_by_ip[ip] = remaining

        viewer: ViewerSession | None = None
        try:
            try:
                raw_auth = await asyncio.wait_for(ws.recv(), timeout=AUTH_TIMEOUT_SECONDS)
            except TimeoutError:
                throttle.record_failure(ip)
                try:
                    await ws.close(1008, "Auth timeout")
                except (ConnectionClosed, OSError):
                    pass
                return

            if not isinstance(raw_auth, str) or _frame_byte_len(raw_auth) > PRE_AUTH_MAX_BYTES:
                throttle.record_failure(ip)
                try:
                    await ws.close(1008, "Invalid auth frame")
                except (ConnectionClosed, OSError):
                    pass
                return

            try:
                auth_msg = json.loads(raw_auth)
            except json.JSONDecodeError:
                throttle.record_failure(ip)
                try:
                    await ws.close(1008, "Malformed auth")
                except (ConnectionClosed, OSError):
                    pass
                return

            if not isinstance(auth_msg, dict):
                throttle.record_failure(ip)
                await ws.close(1008, "Invalid auth")
                return

            role = auth_msg.get("role")
            token = auth_msg.get("token")
            if role not in ("display", "remote") or not isinstance(token, str):
                throttle.record_failure(ip)
                await ws.close(1008, "Invalid credentials")
                return

            expected_tok = display_token if role == "display" else remote_token
            if not secrets.compare_digest(token, expected_tok):
                throttle.record_failure(ip)
                await ws.close(1008, "Unauthorized")
                return

            # Re-check authenticated viewer cap after auth completes (prevents race).
            if len(viewers) >= MAX_CONNECTIONS:
                await ws.close(1013, "Too many connections")
                return

            throttle.clear(ip)
            release_pre_auth()
            ua = _sanitize_ua(auth_msg.get("ua"))
            client_id = secrets.token_hex(6)
            viewer = ViewerSession(
                id=client_id,
                role=role,
                ip=ip,
                ua=ua,
                connected_at=int(time.time() * 1000),
                ws=ws,
            )

            welcome_ok = await _send_json_safe(
                ws,
                {"type": "welcome", "role": role, "clientId": client_id},
                lock=viewer.send_lock,
            )
            if not welcome_ok:
                return

            viewers[client_id] = viewer
            viewer.writer_task = asyncio.create_task(viewer_writer(viewer))
            if latest_state is not None:
                enqueue_state(viewer, latest_state)
            await emit_devices()

            async for msg_raw in ws:
                if role == "display":
                    # Read-only displays may not send any post-auth frames.
                    await ws.close(1008, "Display is read-only")
                    return
                if not isinstance(msg_raw, str):
                    await ws.close(1008, "Text frames only")
                    return
                try:
                    msg = json.loads(msg_raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict) or msg.get("type") != "command":
                    continue
                req_id = msg.get("requestId")
                action = msg.get("action")
                if not isinstance(req_id, str) or not (1 <= len(req_id) <= MAX_REQUEST_ID_LEN):
                    continue
                if not isinstance(action, str) or action not in VALID_REMOTE_ACTIONS:
                    await _send_json_safe(
                        ws,
                        {"type": "ack", "requestId": req_id, "ok": False, "error": "Invalid action."},
                        lock=viewer.send_lock,
                    )
                    continue
                cmd: dict = {
                    "type": "command",
                    "clientId": client_id,
                    "requestId": req_id,
                    "action": action,
                }
                if "value" in msg:
                    val = msg["value"]
                    if action != "send" or not isinstance(val, str) or len(val) > REMOTE_MAX_SCRIPT_CHARS:
                        await _send_json_safe(
                            ws,
                            {"type": "ack", "requestId": req_id, "ok": False, "error": "Invalid command payload."},
                            lock=viewer.send_lock,
                        )
                        continue
                    cmd["value"] = val
                await emit(cmd)
        except ConnectionClosed:
            pass
        finally:
            release_pre_auth()
            if viewer is not None:
                viewers.pop(viewer.id, None)
                if viewer.writer_task is not None:
                    viewer.writer_task.cancel()
                    try:
                        await viewer.writer_task
                    except asyncio.CancelledError:
                        pass
                await emit_devices()

    async def start_lan_server(bind_ip: str, bind_port: int) -> tuple[Server, int]:
        bound = {
            "port": bind_port,
            "address": f"{bind_ip}:{bind_port}",
            "origin": f"http://{bind_ip}:{bind_port}",
        }
        srv = await serve(
            handle_viewer,
            bind_ip,
            bind_port,
            process_request=make_route(bound),
            compression=None,
            max_size=REMOTE_MAX_BYTES,
            close_timeout=1,
            ping_interval=5,
            ping_timeout=10,
            server_header=None,
        )
        actual_port = bind_port
        if srv.sockets:
            actual_port = int(srv.sockets[0].getsockname()[1])
        bound["port"] = actual_port
        bound["address"] = f"{bind_ip}:{actual_port}"
        bound["origin"] = f"http://{bind_ip}:{actual_port}"
        return srv, actual_port

    async def close_viewers(target_ids: list[str], code: int, reason: str) -> None:
        tasks = []
        for cid in target_ids:
            v = viewers.get(cid)
            if v is not None:
                tasks.append(v.ws.close(code, reason))
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    try:
        lan_server, current_port = await start_lan_server(current_ip, current_port)
    except OSError as exc:
        await emit({"type": "error", "error": f"Could not start wireless server: {exc}"})
        return

    with KeepAwake():
        try:
            await emit(build_session_payload())
            async for raw in host:
                if not isinstance(raw, str):
                    break
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                msg_type = msg.get("type")

                if msg_type == "state":
                    if "script" in msg and msg["script"] is not None:
                        latest_script = msg["script"]
                    latest_state = dict(msg)
                    for viewer in list(viewers.values()):
                        enqueue_state(viewer, latest_state)

                elif msg_type == "set_ip":
                    new_ip = msg.get("ip")
                    if not isinstance(new_ip, str):
                        await emit({"type": "error", "error": "Invalid IP address."})
                        continue
                    ips = await asyncio.to_thread(list_private_ipv4)
                    allowed_ips = {item["ip"] for item in ips}
                    if new_ip not in allowed_ips:
                        await emit({"type": "error", "error": f"Address {new_ip} is not available."})
                        continue
                    if new_ip == current_ip:
                        await emit(build_session_payload())
                        continue
                    try:
                        new_port = find_free_port(new_ip, preferred=PREFERRED_LAN_PORT, attempts=10)
                        new_server, actual_new_port = await start_lan_server(new_ip, new_port)
                    except OSError as exc:
                        await emit({"type": "error", "error": f"Could not bind {new_ip}: {exc}"})
                        continue
                    old_server = lan_server
                    lan_server = new_server
                    current_ip = new_ip
                    current_port = actual_new_port
                    await close_viewers(list(viewers.keys()), 4002, "Host switched network")
                    old_server.close()
                    try:
                        await asyncio.wait_for(old_server.wait_closed(), timeout=OLD_SERVER_CLOSE_TIMEOUT)
                    except TimeoutError:
                        pass
                    await emit(build_session_payload())

                elif msg_type == "regenerate":
                    role = msg.get("role")
                    if role == "display":
                        display_token = secrets.token_urlsafe(24)
                    elif role == "remote":
                        remote_token = secrets.token_urlsafe(24)
                    else:
                        await emit({"type": "error", "error": "Invalid token role."})
                        continue
                    to_kick = [cid for cid, v in viewers.items() if v.role == role]
                    await close_viewers(to_kick, 4002, "Token regenerated")
                    await emit(build_session_payload())

                elif msg_type == "kick":
                    cid = msg.get("clientId")
                    if isinstance(cid, str) and cid in viewers:
                        await close_viewers([cid], 4002, "Removed by host")

                elif msg_type == "ack":
                    cid = msg.get("clientId")
                    if not isinstance(cid, str):
                        continue
                    target = viewers.get(cid)
                    if target is not None and target.role == "remote":
                        ack_payload = {k: v for k, v in msg.items() if k != "clientId"}
                        await _send_json_safe(target.ws, ack_payload, lock=target.send_lock)
        except ConnectionClosed:
            pass
        finally:
            await close_viewers(list(viewers.keys()), 1001, "Session ended")
            for v in list(viewers.values()):
                if v.writer_task is not None:
                    v.writer_task.cancel()
            lan_server.close()
            try:
                await asyncio.wait_for(lan_server.wait_closed(), timeout=OLD_SERVER_CLOSE_TIMEOUT)
            except TimeoutError:
                pass
