"""Tests for low-latency /voice decoding pipeline and edge cases."""

from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import websockets

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import server  # noqa: E402


class _FakeStream:
    def __init__(self, hotwords: str | None = None) -> None:
        self.hotwords = hotwords
        self.chunks: list[int] = []
        self.resets = 0
        self.text = ""


class _FakeRecognizer:
    """Thread-safe fake recognizer simulating slow decode bursts."""

    def __init__(self, decode_delay_s: float = 0.04) -> None:
        self.decode_delay_s = decode_delay_s
        self.lock = threading.Lock()
        self.streams_created = 0
        self.decode_calls = 0
        self.batch_sizes: list[int] = []
        self.resets = 0

    def create_stream(self, hotwords: str | None = None) -> _FakeStream:
        with self.lock:
            self.streams_created += 1
        return _FakeStream(hotwords)

    def reset(self, stream: _FakeStream) -> None:
        with self.lock:
            self.resets += 1
        stream.resets += 1
        stream.chunks.clear()
        stream.text = ""

    def is_ready(self, stream: _FakeStream) -> bool:
        return bool(stream.chunks)

    def decode_stream(self, stream: _FakeStream) -> None:
        time.sleep(self.decode_delay_s)
        with self.lock:
            self.decode_calls += 1
            self.batch_sizes.append(sum(stream.chunks))
        total_samples = sum(stream.chunks)
        stream.chunks.clear()
        stream.text = f"decoded {total_samples}"

    def get_result(self, stream: _FakeStream) -> str:
        return stream.text

    def is_endpoint(self, stream: _FakeStream) -> bool:
        return False


def _accept_fake(recognizer: _FakeRecognizer, stream: _FakeStream, pcm_bytes: bytes) -> tuple[bool, str]:
    usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
    if usable > 0:
        stream.chunks.append(usable // 2)
    while recognizer.is_ready(stream):
        recognizer.decode_stream(stream)
    return False, recognizer.get_result(stream)


class VoicePipelineTests(unittest.TestCase):
    def test_asr_defaults_use_fast_greedy_single_thread(self) -> None:
        self.assertEqual(server.ASR_DECODING_METHOD, "greedy_search")
        self.assertEqual(server.ASR_NUM_THREADS, 1)
        self.assertGreaterEqual(server.MAX_BUFFERED_AUDIO_BYTES, server.MAX_AUDIO_FRAME_BYTES)
        self.assertEqual(server.MAX_BUFFERED_AUDIO_BYTES % 2, 0)

    def test_coalescing_reset_and_hotwords_no_stream_wipe(self) -> None:
        fake_rec = _FakeRecognizer(decode_delay_s=0.05)

        async def scenario() -> None:
            stop = asyncio.Event()
            ready_q: asyncio.Queue[tuple[str, int]] = asyncio.Queue()

            def on_ready(origin: str, port: int) -> None:
                ready_q.put_nowait((origin, port))

            with (
                mock.patch.object(server, "_load_speech_engine", return_value=(fake_rec, None, None)),
                mock.patch.object(server, "_accept_audio", side_effect=_accept_fake),
            ):
                task = asyncio.create_task(server.run_server("127.0.0.1", 0, stop_event=stop, ready_cb=on_ready))
                origin, _port = await asyncio.wait_for(ready_q.get(), timeout=5.0)
                ws_url = origin.replace("http://", "ws://") + "/voice"
                try:
                    async with websockets.connect(ws_url, origin=origin) as ws:
                        hello = json.loads(await asyncio.wait_for(ws.recv(), timeout=2.0))
                        self.assertEqual(hello.get("type"), "aliases")

                        # Sending hotwords under greedy_search (hw_tokenizer=None) must NOT recreate the stream.
                        streams_before = fake_rec.streams_created
                        await ws.send(json.dumps({"cmd": "hotwords", "words": ["welcome", "friend"]}))

                        # Send a burst of 5 PCM16 frames (640 samples each = 1280 bytes) while decoder is busy.
                        frame = b"\x00\x01" * 640
                        for _ in range(5):
                            await ws.send(frame)
                        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=3.0))
                        self.assertEqual(msg[1], False)
                        self.assertTrue(msg[0].startswith("decoded "))
                        self.assertEqual(fake_rec.streams_created, streams_before)

                        # Sending odd-byte frame must not crash or corrupt alignment.
                        await ws.send(b"\x01\x02\x03")
                        msg2 = json.loads(await asyncio.wait_for(ws.recv(), timeout=3.0))
                        self.assertEqual(msg2[0], "decoded 1")

                        # Reset clears pending stale audio cleanly and resets the stream.
                        await ws.send(frame)
                        await ws.send(json.dumps({"cmd": "reset"}))
                        await asyncio.sleep(0.15)
                        self.assertGreaterEqual(fake_rec.resets, 1)

                        # Oversized frame still closes with 1009.
                        await ws.send(b"\x00" * (server.MAX_AUDIO_FRAME_BYTES + 2))
                        with self.assertRaises(websockets.exceptions.ConnectionClosedError) as ctx:
                            await asyncio.wait_for(ws.recv(), timeout=2.0)
                        self.assertEqual(ctx.exception.rcvd.code, 1009)
                finally:
                    stop.set()
                    await asyncio.wait_for(task, timeout=5.0)

        asyncio.run(scenario())
        # Burst of 5 frames coalesced into fewer decode calls than frames sent.
        self.assertLess(fake_rec.decode_calls, 7)


if __name__ == "__main__":
    unittest.main()
