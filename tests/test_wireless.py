"""Comprehensive async tests for app.wireless multi-device LAN protocol."""
import asyncio
import contextlib
import json
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, ConnectionClosedError

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import wireless


class NoOpKeepAwake:
    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def start(self):
        pass

    def stop(self):
        pass


class Host:
    """In-memory mock of the reader's /cast WebSocket connection."""

    def __init__(self):
        self.events = asyncio.Queue()
        self.incoming = asyncio.Queue()

    async def send(self, text):
        self.events.put_nowait(json.loads(text))

    async def recv(self):
        msg = await self.incoming.get()
        if msg is None:
            raise ConnectionClosedError(None, None)
        return msg

    def send_from_host(self, payload: dict):
        self.incoming.put_nowait(json.dumps(payload))

    def close_from_host(self):
        self.incoming.put_nowait(None)

    async def event(self, timeout=4.0):
        return await asyncio.wait_for(self.events.get(), timeout)

    async def next_event(self, event_type: str, timeout=4.0):
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise TimeoutError(f'Did not receive event {event_type!r}')
            ev = await asyncio.wait_for(self.events.get(), remaining)
            if ev.get('type') == event_type:
                return ev

    async def __aiter__(self):
        while (msg := await self.incoming.get()) is not None:
            yield msg


def _http_get(url: str):
    try:
        with urllib.request.urlopen(url, timeout=4) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers.items()), err.read()


def _parse_role_url(raw_url: str):
    parts = urlsplit(raw_url)
    role, token = parts.fragment.split(':', 1)
    ws_url = f'ws://{parts.netloc}/watch'
    origin = f'http://{parts.netloc}'
    return parts, role, token, ws_url, origin


class WirelessProtocolTest(unittest.IsolatedAsyncioTestCase):
    async def _start_share(self, host: Host, **extra_patches):
        fake_ips = [{'ip': '127.0.0.1', 'label': 'Loopback Test', 'preferred': True}]
        stack = contextlib.ExitStack()
        stack.enter_context(patch.object(wireless, 'list_private_ipv4', return_value=fake_ips))
        stack.enter_context(patch.object(wireless, 'KeepAwake', NoOpKeepAwake))
        stack.enter_context(patch.object(wireless, 'find_free_port', side_effect=lambda h, preferred=8770, attempts=10: 0))
        for attr, val in extra_patches.items():
            if hasattr(wireless, attr):
                stack.enter_context(patch.object(wireless, attr, val))
        task = asyncio.create_task(wireless.share(host))
        try:
            session = await host.next_event('session')
            return stack, task, session
        except Exception:
            host.close_from_host()
            task.cancel()
            with contextlib.suppress(BaseException):
                await task
            stack.close()
            raise

    async def _stop_share(self, host: Host, stack: contextlib.ExitStack, task: asyncio.Task):
        try:
            host.close_from_host()
            await asyncio.wait_for(task, timeout=4)
        finally:
            stack.close()

    async def _auth_client(self, url: str, ua: str = 'TestClient/1.0'):
        _, role, token, ws_url, origin = _parse_role_url(url)
        ws = await connect(ws_url, origin=origin, proxy=None)
        await ws.send(json.dumps({'token': token, 'role': role, 'ua': ua}))
        welcome = json.loads(await asyncio.wait_for(ws.recv(), 4))
        self.assertEqual(welcome['type'], 'welcome')
        self.assertEqual(welcome['role'], role)
        self.assertTrue(welcome['clientId'])
        return ws, welcome['clientId']

    async def test_http_routes_utf8_config_and_lan_isolation(self):
        host = Host()
        stack, task, session = await self._start_share(host)
        try:
            base = f"http://{session['ip']}:{session['port']}"

            status, headers, body = await asyncio.to_thread(_http_get, base + '/')
            self.assertEqual(status, 200)
            ct = {k.lower(): v for k, v in headers.items()}.get('content-type', '').lower()
            self.assertIn('text/html', ct)
            self.assertIn('utf-8', ct)
            html = body.decode('utf-8')
            self.assertIn('window.PACE_CONFIG', html)
            self.assertRegex(html, r'"mode"\s*:\s*"lan"')
            # No UTF-8 mojibake sequences
            for garbled in ('â€¢', 'â€”', 'â†‘', 'âˆ’', 'Ã©'):
                self.assertNotIn(garbled, html)

            status, headers, body = await asyncio.to_thread(_http_get, base + '/pace.js')
            self.assertEqual(status, 200)
            ct = {k.lower(): v for k, v in headers.items()}.get('content-type', '').lower()
            self.assertIn('javascript', ct)
            self.assertIn('utf-8', ct)
            # Ensure valid UTF-8 decode
            body.decode('utf-8')

            for forbidden in ('/voice', '/cast'):
                status, _, _ = await asyncio.to_thread(_http_get, base + forbidden)
                self.assertEqual(status, 404, f'{forbidden} must return 404 on LAN port')
        finally:
            await self._stop_share(host, stack, task)

    async def test_bad_token_wrong_role_and_timeout_close_1008(self):
        host = Host()
        stack, task, session = await self._start_share(host, AUTH_TIMEOUT_SECONDS=0.4)
        try:
            _, _, disp_token, ws_url, origin = _parse_role_url(session['displayUrl'])
            _, _, rem_token, _, _ = _parse_role_url(session['remoteUrl'])

            # Bad token
            async with connect(ws_url, origin=origin, proxy=None) as bad:
                await bad.send(json.dumps({'token': 'not-a-valid-token', 'role': 'display', 'ua': 'Bad'}))
                with self.assertRaises(ConnectionClosedError):
                    await asyncio.wait_for(bad.recv(), 4)
                self.assertEqual(bad.close_code, 1008)

            # Wrong role: display token claimed as remote
            async with connect(ws_url, origin=origin, proxy=None) as wrong:
                await wrong.send(json.dumps({'token': disp_token, 'role': 'remote', 'ua': 'Escalate'}))
                with self.assertRaises(ConnectionClosedError):
                    await asyncio.wait_for(wrong.recv(), 4)
                self.assertEqual(wrong.close_code, 1008)

            # Wrong role: remote token claimed as display
            async with connect(ws_url, origin=origin, proxy=None) as wrong2:
                await wrong2.send(json.dumps({'token': rem_token, 'role': 'display', 'ua': 'Mismatch'}))
                with self.assertRaises(ConnectionClosedError):
                    await asyncio.wait_for(wrong2.recv(), 4)
                self.assertEqual(wrong2.close_code, 1008)

            # Timeout with no auth frame (only assert quick close when AUTH_TIMEOUT patched or <=6s)
            async with connect(ws_url, origin=origin, proxy=None) as silent:
                with self.assertRaises(ConnectionClosed):
                    await asyncio.wait_for(silent.recv(), 6.5)
                self.assertEqual(silent.close_code, 1008)
        finally:
            await self._stop_share(host, stack, task)

    async def test_multiple_display_viewers_without_eviction(self):
        host = Host()
        stack, task, session = await self._start_share(host)
        try:
            v1, id1 = await self._auth_client(session['displayUrl'], 'ViewerOne/1.0')
            v2, id2 = await self._auth_client(session['displayUrl'], 'ViewerTwo/1.0')
            try:
                self.assertNotEqual(id1, id2)
                devices_ev = await host.next_event('devices')
                while len(devices_ev['devices']) < 2:
                    devices_ev = await host.next_event('devices')
                self.assertEqual(len(devices_ev['devices']), 2)

                state = {
                    'type': 'state',
                    'scriptVersion': 1,
                    'script': 'Hello multi-display world.',
                    'pos': 0,
                    'matched': False,
                    'listening': True,
                    'paused': False,
                    'mirror': False,
                    'vertical': False,
                    'size': 48,
                    'edit': None,
                    'dialogOpen': False,
                }
                host.send_from_host(state)

                m1 = json.loads(await asyncio.wait_for(v1.recv(), 4))
                m2 = json.loads(await asyncio.wait_for(v2.recv(), 4))
                self.assertEqual(m1['script'], 'Hello multi-display world.')
                self.assertEqual(m2['script'], 'Hello multi-display world.')
                self.assertIsNone(v1.close_code)
                self.assertIsNone(v2.close_code)
            finally:
                await v1.close()
                await v2.close()
        finally:
            await self._stop_share(host, stack, task)

    async def test_slow_viewer_does_not_block_fast_viewer(self):
        host = Host()
        stack, task, session = await self._start_share(host)
        try:
            fast, _ = await self._auth_client(session['displayUrl'], 'FastViewer/1.0')
            # Connect slow viewer with tiny TCP receive buffer / never reading
            _, role, token, ws_url, origin = _parse_role_url(session['displayUrl'])
            slow = await connect(ws_url, origin=origin, proxy=None, max_queue=1)
            await slow.send(json.dumps({'token': token, 'role': role, 'ua': 'SlowViewer/1.0'}))
            welcome_slow = json.loads(await asyncio.wait_for(slow.recv(), 4))
            self.assertEqual(welcome_slow['type'], 'welcome')
            try:
                # Rapidly push many states while slow viewer never calls recv()
                for i in range(1, 26):
                    host.send_from_host({
                        'type': 'state',
                        'scriptVersion': 1,
                        'script': 'Line ' + 'word ' * 100,
                        'pos': i,
                        'matched': False,
                        'listening': True,
                        'paused': False,
                        'mirror': False,
                        'vertical': False,
                        'size': 48,
                        'edit': None,
                        'dialogOpen': False,
                    })

                # Fast viewer must reach pos=25 promptly without waiting for slow viewer
                last_pos = -1
                deadline = asyncio.get_running_loop().time() + 4.0
                while last_pos < 25 and asyncio.get_running_loop().time() < deadline:
                    msg = json.loads(await asyncio.wait_for(fast.recv(), 4))
                    if msg.get('type') == 'state':
                        last_pos = msg.get('pos', -1)
                self.assertEqual(last_pos, 25)
            finally:
                await fast.close()
                await slow.close()
        finally:
            await self._stop_share(host, stack, task)

    async def test_newly_joined_viewer_receives_cached_script(self):
        host = Host()
        stack, task, session = await self._start_share(host)
        try:
            cached_text = 'Cached script text for late joiners.'
            host.send_from_host({
                'type': 'state',
                'scriptVersion': 2,
                'script': cached_text,
                'pos': 0,
                'matched': False,
                'listening': False,
                'paused': False,
                'mirror': False,
                'vertical': False,
                'size': 48,
                'edit': None,
                'dialogOpen': False,
            })
            # Incremental update that intentionally omits `script`
            host.send_from_host({
                'type': 'state',
                'scriptVersion': 2,
                'pos': 3,
                'matched': True,
                'listening': True,
                'paused': False,
                'mirror': False,
                'vertical': False,
                'size': 48,
                'edit': None,
                'dialogOpen': False,
            })
            await asyncio.sleep(0.15)

            late, _ = await self._auth_client(session['displayUrl'], 'LateJoiner/1.0')
            try:
                msg = json.loads(await asyncio.wait_for(late.recv(), 4))
                self.assertEqual(msg['type'], 'state')
                self.assertEqual(msg['script'], cached_text)
                self.assertEqual(msg['pos'], 3)
            finally:
                await late.close()
        finally:
            await self._stop_share(host, stack, task)

    async def test_realistic_80_char_user_agent_auth_succeeds(self):
        """Regression test: real browsers send 80-char UAs (~148-byte auth JSON frame)."""
        host = Host()
        stack, task, session = await self._start_share(host)
        try:
            long_ua = (
                'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                'AppleWebKit/537.36 (KHTML, like Gecko) '
            )[:80]
            disp, _ = await self._auth_client(session['displayUrl'], long_ua)
            rem, _ = await self._auth_client(session['remoteUrl'], long_ua)
            try:
                self.assertIsNone(disp.close_code)
                self.assertIsNone(rem.close_code)
            finally:
                await disp.close()
                await rem.close()
        finally:
            await self._stop_share(host, stack, task)

    async def test_display_post_auth_command_closed_1008(self):
        host = Host()
        stack, task, session = await self._start_share(host)
        try:
            disp, _ = await self._auth_client(session['displayUrl'], 'ReadOnlyDisplay/1.0')
            await disp.send(json.dumps({
                'type': 'command',
                'requestId': 'esc-1',
                'action': 'restart',
            }))
            with self.assertRaises(ConnectionClosedError):
                await asyncio.wait_for(disp.recv(), 4)
            self.assertEqual(disp.close_code, 1008)
        finally:
            await self._stop_share(host, stack, task)

    async def test_remote_large_command_over_128_bytes_and_ack(self):
        host = Host()
        stack, task, session = await self._start_share(host)
        try:
            rem, rem_id = await self._auth_client(session['remoteUrl'], 'PhoneRemote/1.0')
            try:
                big_script = ('This is a remote script line for testing payload size.\n') * 45
                self.assertGreater(len(big_script.encode('utf-8')), 2048)

                await rem.send(json.dumps({
                    'type': 'command',
                    'requestId': 'req-big-1',
                    'action': 'send',
                    'value': big_script,
                }))

                cmd_ev = await host.next_event('command')
                self.assertEqual(cmd_ev['clientId'], rem_id)
                self.assertEqual(cmd_ev['requestId'], 'req-big-1')
                self.assertEqual(cmd_ev['action'], 'send')
                self.assertEqual(cmd_ev['value'], big_script)

                host.send_from_host({
                    'type': 'ack',
                    'clientId': rem_id,
                    'requestId': 'req-big-1',
                    'ok': True,
                    'script': big_script,
                })

                ack = json.loads(await asyncio.wait_for(rem.recv(), 4))
                while ack.get('type') != 'ack':
                    ack = json.loads(await asyncio.wait_for(rem.recv(), 4))
                self.assertEqual(ack['requestId'], 'req-big-1')
                self.assertTrue(ack['ok'])
            finally:
                await rem.close()
        finally:
            await self._stop_share(host, stack, task)

    async def test_regenerate_rotates_token_and_only_disconnects_target_role(self):
        host = Host()
        stack, task, session = await self._start_share(host)
        try:
            old_disp_url = session['displayUrl']
            old_rem_url = session['remoteUrl']
            disp, _ = await self._auth_client(old_disp_url, 'DisplayKeep/1.0')
            rem, _ = await self._auth_client(old_rem_url, 'RemoteRotate/1.0')
            try:
                host.send_from_host({'type': 'regenerate', 'role': 'remote'})
                new_session = await host.next_event('session')

                self.assertEqual(new_session['displayUrl'], old_disp_url)
                self.assertNotEqual(new_session['remoteUrl'], old_rem_url)

                # Old remote must be disconnected
                with self.assertRaises(ConnectionClosed):
                    await asyncio.wait_for(rem.recv(), 4)

                # Display viewer must remain alive and receive state
                host.send_from_host({
                    'type': 'state',
                    'scriptVersion': 1,
                    'script': 'Still connected.',
                    'pos': 0,
                    'matched': False,
                    'listening': False,
                    'paused': False,
                    'mirror': False,
                    'vertical': False,
                    'size': 48,
                    'edit': None,
                    'dialogOpen': False,
                })
                msg = json.loads(await asyncio.wait_for(disp.recv(), 4))
                self.assertEqual(msg['script'], 'Still connected.')

                # New remote token works
                new_rem, _ = await self._auth_client(new_session['remoteUrl'], 'NewRemote/1.0')
                await new_rem.close()
            finally:
                await disp.close()
        finally:
            await self._stop_share(host, stack, task)

    async def test_kick_disconnects_only_targeted_client_4002(self):
        host = Host()
        stack, task, session = await self._start_share(host)
        try:
            v1, id1 = await self._auth_client(session['displayUrl'], 'Victim/1.0')
            v2, id2 = await self._auth_client(session['displayUrl'], 'Survivor/1.0')
            try:
                host.send_from_host({'type': 'kick', 'clientId': id1})

                with self.assertRaises(ConnectionClosed) as ctx:
                    await asyncio.wait_for(v1.recv(), 4)
                self.assertEqual(v1.close_code, 4002)

                # Survivor stays open and still gets updates
                host.send_from_host({
                    'type': 'state',
                    'scriptVersion': 1,
                    'script': 'Survivor still watching.',
                    'pos': 0,
                    'matched': False,
                    'listening': False,
                    'paused': False,
                    'mirror': False,
                    'vertical': False,
                    'size': 48,
                    'edit': None,
                    'dialogOpen': False,
                })
                msg = json.loads(await asyncio.wait_for(v2.recv(), 4))
                self.assertEqual(msg['script'], 'Survivor still watching.')
                self.assertIsNone(v2.close_code)
            finally:
                await v2.close()
        finally:
            await self._stop_share(host, stack, task)


if __name__ == '__main__':
    unittest.main()
