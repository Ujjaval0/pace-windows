"""Regression tests for security hardening, validation, and edge cases."""
from __future__ import annotations

import asyncio
import http.client
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import paths, server, wireless


class _NoOpKeepAwake:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _MockHost:
    def __init__(self):
        self.events: asyncio.Queue = asyncio.Queue()
        self.incoming: asyncio.Queue = asyncio.Queue()

    async def send(self, text: str) -> None:
        self.events.put_nowait(json.loads(text))

    def push(self, payload: dict) -> None:
        self.incoming.put_nowait(json.dumps(payload))

    def close(self) -> None:
        self.incoming.put_nowait(None)

    async def next_event(self, event_type: str, timeout: float = 4.0) -> dict:
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            rem = deadline - asyncio.get_running_loop().time()
            if rem <= 0:
                raise TimeoutError(f"Timed out waiting for {event_type!r}")
            ev = await asyncio.wait_for(self.events.get(), rem)
            if ev.get("type") == event_type:
                return ev

    async def __aiter__(self):
        while (msg := await self.incoming.get()) is not None:
            yield msg


def _http_req(host: str, port: int, method: str, path: str, headers: dict[str, str] | None = None):
    conn = http.client.HTTPConnection(host, port, timeout=4.0)
    try:
        hdrs = {"Host": f"{host}:{port}"}
        if headers:
            hdrs.update(headers)
        conn.request(method, path, headers=hdrs)
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
    finally:
        conn.close()


class ServerHardeningTest(unittest.IsolatedAsyncioTestCase):
    async def test_security_headers_methods_query_string_and_no_server_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_no_model = os.environ.get("PACE_NO_MODEL")
            os.environ["PACE_NO_MODEL"] = "1"
            stop = asyncio.Event()
            ready = asyncio.Event()
            info: dict = {}

            def on_ready(origin: str, port: int) -> None:
                info["origin"] = origin
                info["port"] = port
                ready.set()

            with patch.object(paths, "user_data_dir", return_value=Path(tmp)):
                task = asyncio.create_task(server.run_server("127.0.0.1", 0, stop_event=stop, ready_cb=on_ready))
                await asyncio.wait_for(ready.wait(), 10.0)
                try:
                    port = info["port"]
                    # GET / includes all hardening headers and omits Server header
                    st, hdrs, _ = await asyncio.to_thread(_http_req, "127.0.0.1", port, "GET", "/?v=1")
                    self.assertEqual(st, 200)
                    self.assertNotIn("server", hdrs)
                    self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
                    self.assertEqual(hdrs.get("referrer-policy"), "no-referrer")
                    self.assertEqual(hdrs.get("x-frame-options"), "DENY")
                    self.assertEqual(hdrs.get("cross-origin-resource-policy"), "same-origin")
                    self.assertIn("permissions-policy", hdrs)
                    csp = hdrs.get("content-security-policy", "")
                    self.assertIn("media-src 'self' data: blob:;", csp)
                    self.assertIn(f"connect-src 'self' ws://127.0.0.1:{port};", csp)

                    # Default (LAN) CSP stays locked down without blob: or 'self' HTTP connect
                    lan_csp = server.build_csp("192.168.1.10:5555")
                    self.assertIn("media-src 'self' data:;", lan_csp)
                    self.assertNotIn("blob:", lan_csp)
                    self.assertIn("connect-src ws://192.168.1.10:5555;", lan_csp)

                    # HEAD /aliases returns 200 with empty body
                    st_h, hdrs_h, body_h = await asyncio.to_thread(_http_req, "127.0.0.1", port, "HEAD", "/aliases")
                    self.assertEqual(st_h, 200)
                    self.assertEqual(body_h, b"")
                    self.assertIn("default-src 'none'", hdrs_h.get("content-security-policy", ""))

                    # POST/PUT/DELETE/OPTIONS rejected with 405
                    for meth in ("POST", "PUT", "DELETE", "OPTIONS"):
                        st_m, hdrs_m, _ = await asyncio.to_thread(_http_req, "127.0.0.1", port, meth, "/aliases")
                        self.assertEqual(st_m, 405, f"{meth} /aliases should return 405")
                        self.assertIn("GET", hdrs_m.get("allow", ""))

                    # Case-insensitive Host match works, wrong port still 403
                    st_ci, _, _ = await asyncio.to_thread(_http_req, "127.0.0.1", port, "GET", "/", {"Host": f"127.0.0.1:{port}"})
                    self.assertEqual(st_ci, 200)
                    st_bad, _, _ = await asyncio.to_thread(_http_req, "127.0.0.1", port, "GET", "/", {"Host": f"127.0.0.1:{port + 1}"})
                    self.assertEqual(st_bad, 403)
                finally:
                    stop.set()
                    await asyncio.wait_for(task, 5.0)
                    if old_no_model is None:
                        os.environ.pop("PACE_NO_MODEL", None)
                    else:
                        os.environ["PACE_NO_MODEL"] = old_no_model

    async def test_aliases_length_cap_ascii_filter_and_atomic_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(paths, "user_data_dir", return_value=Path(tmp)):
                saved = server._save_aliases({
                    "promter": "prompter",
                    "hugekey": "a" * 100_000,
                    "a" * 40: "valid",
                    "bad1": "word",
                    "café": "coffee",
                    "same": "same",
                })
                self.assertEqual(saved, {"promter": "prompter"})
                alias_path = Path(tmp) / "aliases.json"
                self.assertTrue(alias_path.is_file())
                self.assertLess(alias_path.stat().st_size, 100)
                # Ensure no leftover temp files
                self.assertEqual(list(Path(tmp).glob(".aliases-*.tmp")), [])
                # Invalid update must NOT overwrite or delete an existing valid alias
                merged = server._merge_and_save_aliases({"promter": "bad1", "other": "word"})
                self.assertEqual(merged, {"promter": "prompter", "other": "word"})

    async def test_load_aliases_returns_empty_on_permission_error(self):
        with patch.object(Path, "is_file", side_effect=PermissionError("Access denied")):
            self.assertEqual(server._load_aliases(), {})

    async def test_format_host_port_ipv6(self):
        self.assertEqual(server._format_host_port("127.0.0.1", 8769), "127.0.0.1:8769")
        self.assertEqual(server._format_host_port("::1", 8769), "[::1]:8769")
        self.assertEqual(server._format_host_port("[::1]", 8769), "[::1]:8769")

    async def test_inject_config_escapes_script_breakout(self):
        html, _ = server.inject_config("<html><head></head><body></body></html>", {"x": "</script><script>alert(1)"})
        self.assertNotIn("</script><script>alert", html)
        self.assertIn("\\u003c/script>", html)

    async def test_duplicate_cast_session_replaces_previous_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_no_model = os.environ.get("PACE_NO_MODEL")
            os.environ["PACE_NO_MODEL"] = "1"
            stop = asyncio.Event()
            ready = asyncio.Event()
            info: dict = {}

            def on_ready(origin: str, port: int) -> None:
                info["origin"] = origin
                info["port"] = port
                ready.set()

            fake_ips = [{"ip": "127.0.0.1", "label": "Loopback", "preferred": True}]
            with patch.object(paths, "user_data_dir", return_value=Path(tmp)), \
                 patch.object(wireless, "list_private_ipv4", return_value=fake_ips), \
                 patch.object(wireless, "KeepAwake", _NoOpKeepAwake), \
                 patch.object(wireless, "find_free_port", return_value=0):
                task = asyncio.create_task(server.run_server("127.0.0.1", 0, stop_event=stop, ready_cb=on_ready))
                await asyncio.wait_for(ready.wait(), 10.0)
                try:
                    origin = info["origin"]
                    ws1 = await connect(f"ws://127.0.0.1:{info['port']}/cast", origin=origin, proxy=None)
                    s1 = json.loads(await asyncio.wait_for(ws1.recv(), 4.0))
                    self.assertEqual(s1["type"], "session")

                    ws2 = await connect(f"ws://127.0.0.1:{info['port']}/cast", origin=origin, proxy=None)
                    s2 = json.loads(await asyncio.wait_for(ws2.recv(), 4.0))
                    self.assertEqual(s2["type"], "session")

                    # First session must be closed cleanly when replaced
                    with self.assertRaises(ConnectionClosed):
                        await asyncio.wait_for(ws1.recv(), 4.0)
                    await ws2.close()
                finally:
                    stop.set()
                    await asyncio.wait_for(task, 5.0)
                    if old_no_model is None:
                        os.environ.pop("PACE_NO_MODEL", None)
                    else:
                        os.environ["PACE_NO_MODEL"] = old_no_model


class WirelessHardeningTest(unittest.IsolatedAsyncioTestCase):
    async def test_auth_throttle_prunes_expired_and_caps_entries(self):
        with patch.object(wireless.time, "monotonic", return_value=1000.0):
            th = wireless._AuthThrottle()
            for i in range(1500):
                th.record_failure(f"10.0.{i // 256}.{i % 256}")
            self.assertLessEqual(len(th._failures), wireless.MAX_THROTTLED_IPS)

            for i in range(600):
                ip = f"192.168.{i // 256}.{i % 256}"
                for _ in range(wireless.FAIL_THRESHOLD):
                    th.record_failure(ip)
            self.assertEqual(len(th._blocked_until), 600)

        # Advance beyond cooldown; next record_failure must prune expired entries
        with patch.object(wireless.time, "monotonic", return_value=2000.0):
            th.record_failure("10.9.9.9")
            self.assertEqual(len(th._blocked_until), 0)
            self.assertEqual(list(th._failures.keys()), ["10.9.9.9"])

    async def test_set_ip_rejects_disallowed_private_ip_without_crashing(self):
        fake_ips = [{"ip": "127.0.0.1", "label": "Loopback", "preferred": True}]
        host = _MockHost()
        with patch.object(wireless, "list_private_ipv4", return_value=fake_ips), \
             patch.object(wireless, "KeepAwake", _NoOpKeepAwake), \
             patch.object(wireless, "find_free_port", return_value=0):
            task = asyncio.create_task(wireless.share(host))
            try:
                await host.next_event("session")
                host.push({"type": "set_ip", "ip": "10.255.254.253"})
                err = await host.next_event("error")
                self.assertIn("not available", err["error"])
                self.assertFalse(task.done(), "wireless.share must remain alive after invalid set_ip")
            finally:
                host.close()
                await asyncio.wait_for(task, 4.0)

    async def test_remote_command_validation_and_lan_headers(self):
        fake_ips = [{"ip": "127.0.0.1", "label": "Loopback", "preferred": True}]
        host = _MockHost()
        with patch.object(wireless, "list_private_ipv4", return_value=fake_ips), \
             patch.object(wireless, "KeepAwake", _NoOpKeepAwake), \
             patch.object(wireless, "find_free_port", return_value=0):
            task = asyncio.create_task(wireless.share(host))
            try:
                sess = await host.next_event("session")
                ip, port = sess["ip"], sess["port"]
                origin = f"http://{ip}:{port}"
                rem_tok = sess["remoteUrl"].split("#remote:")[1]

                # Check LAN headers + 405 + no server header + /api/scripts blocked on LAN
                st, hdrs, _ = await asyncio.to_thread(_http_req, ip, port, "GET", "/")
                self.assertEqual(st, 200)
                self.assertNotIn("server", hdrs)
                self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
                self.assertEqual(hdrs.get("x-frame-options"), "DENY")
                self.assertIn("microphone=()", hdrs.get("permissions-policy", ""))
                st_post, _, _ = await asyncio.to_thread(_http_req, ip, port, "POST", "/")
                self.assertEqual(st_post, 405)
                for blocked_path in (
                    "/api/scripts",
                    "/api/scripts/import",
                    "/api/scripts/" + "a" * 32,
                    "/api/models",
                    "/api/models/select",
                    "/api/models/install",
                    "/api/models/fr",
                ):
                    st_blk, _, _ = await asyncio.to_thread(_http_req, ip, port, "GET", blocked_path)
                    self.assertEqual(st_blk, 404, f"{blocked_path} must not be exposed on LAN")
                    st_blk_post, _, _ = await asyncio.to_thread(_http_req, ip, port, "POST", blocked_path)
                    self.assertEqual(st_blk_post, 405, f"POST {blocked_path} must be rejected on LAN")

                async with connect(f"ws://{ip}:{port}/watch", origin=origin, proxy=None) as ws:
                    await ws.send(json.dumps({"role": "remote", "token": rem_tok, "ua": "Bad\r\nUA\x00Test"}))
                    welcome = json.loads(await asyncio.wait_for(ws.recv(), 4.0))
                    self.assertEqual(welcome["type"], "welcome")

                    dev_ev = await host.next_event("devices")
                    self.assertNotIn("\r", dev_ev["devices"][0]["ua"])
                    self.assertNotIn("\x00", dev_ev["devices"][0]["ua"])

                    # Non-string requestId ignored
                    await ws.send(json.dumps({"type": "command", "requestId": {"x": 1}, "action": "down"}))
                    # Unknown action rejected with ack ok=False
                    await ws.send(json.dumps({"type": "command", "requestId": "r1", "action": "evil_cmd"}))
                    ack1 = json.loads(await asyncio.wait_for(ws.recv(), 4.0))
                    self.assertEqual(ack1["requestId"], "r1")
                    self.assertFalse(ack1["ok"])

                    # Invalid value payload on non-send action rejected
                    await ws.send(json.dumps({"type": "command", "requestId": "r2", "action": "down", "value": "junk"}))
                    ack2 = json.loads(await asyncio.wait_for(ws.recv(), 4.0))
                    self.assertEqual(ack2["requestId"], "r2")
                    self.assertFalse(ack2["ok"])

                    # Valid command forwarded cleanly
                    await ws.send(json.dumps({"type": "command", "requestId": "r3", "action": "down"}))
                    cmd = await host.next_event("command")
                    self.assertEqual(cmd["requestId"], "r3")
                    self.assertEqual(cmd["action"], "down")

                    # Priority 2 remote parity actions forwarded cleanly
                    for idx, action in enumerate(
                        ("auto_toggle", "wpm_up", "wpm_down", "read_all", "width_lens", "width_studio", "width_wide"),
                        start=10,
                    ):
                        rid = f"p2-{idx}"
                        await ws.send(json.dumps({"type": "command", "requestId": rid, "action": action}))
                        fwd = await host.next_event("command")
                        self.assertEqual(fwd["requestId"], rid)
                        self.assertEqual(fwd["action"], action)
            finally:
                host.close()
                await asyncio.wait_for(task, 4.0)

    async def test_pre_auth_per_ip_limit_does_not_starve_other_legit_clients(self):
        fake_ips = [{"ip": "127.0.0.1", "label": "Loopback", "preferred": True}]
        host = _MockHost()
        with patch.object(wireless, "list_private_ipv4", return_value=fake_ips), \
             patch.object(wireless, "KeepAwake", _NoOpKeepAwake), \
             patch.object(wireless, "find_free_port", return_value=0), \
             patch.object(wireless, "MAX_PRE_AUTH_PER_IP", 2):
            task = asyncio.create_task(wireless.share(host))
            try:
                sess = await host.next_event("session")
                ip, port = sess["ip"], sess["port"]
                origin = f"http://{ip}:{port}"
                disp_tok = sess["displayUrl"].split("#display:")[1]

                # Open 2 idle pre-auth sockets (fills per-IP pre-auth cap)
                idle = [
                    await connect(f"ws://{ip}:{port}/watch", origin=origin, proxy=None)
                    for _ in range(2)
                ]
                await asyncio.sleep(0.1)
                # 3rd pending from same IP is rejected with 1013 (without poisoning throttle)
                with self.assertRaises(ConnectionClosed) as ctx:
                    async with connect(f"ws://{ip}:{port}/watch", origin=origin, proxy=None) as extra:
                        await asyncio.wait_for(extra.recv(), 2.0)
                self.assertEqual(ctx.exception.rcvd.code, 1013)

                # Once an idle socket closes, legit client connects immediately (throttle NOT poisoned)
                await idle[0].close()
                await asyncio.sleep(0.1)
                async with connect(f"ws://{ip}:{port}/watch", origin=origin, proxy=None) as legit:
                    await legit.send(json.dumps({"role": "display", "token": disp_tok, "ua": "Legit"}))
                    w = json.loads(await asyncio.wait_for(legit.recv(), 4.0))
                    self.assertEqual(w["type"], "welcome")

                await idle[1].close()
            finally:
                host.close()
                await asyncio.wait_for(task, 4.0)


if __name__ == "__main__":
    unittest.main()
