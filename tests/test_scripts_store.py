"""Unit and HTTP integration tests for scripts_store and /api/scripts* endpoints."""

from __future__ import annotations

import asyncio
import base64
import http.client
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import paths, scripts_store, server


def _make_simple_pdf(text: str) -> bytes:
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({safe}) Tj ET".encode("latin-1")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /Resources << /Font << /F1 4 0 R >> >> /MediaBox [0 0 612 792] /Contents 5 0 R >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"5 0 obj << /Length {len(stream)} >> stream\n".encode("ascii") + stream + b"\nendstream endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def _make_docx(document_xml: str, extra_entries: dict[str, bytes] | None = None, compress: int = zipfile.ZIP_DEFLATED) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=compress) as zf:
        zf.writestr("word/document.xml", document_xml.encode("utf-8"))
        if extra_entries:
            for name, content in extra_entries.items():
                zf.writestr(name, content)
    return buf.getvalue()


def _http_req(
    host: str,
    port: int,
    method: str,
    path: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
):
    conn = http.client.HTTPConnection(host, port, timeout=5.0)
    try:
        hdrs = {"Host": f"{host}:{port}"}
        if headers:
            hdrs.update(headers)
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
    finally:
        conn.close()


class ScriptsStoreUnitTest(unittest.TestCase):
    def test_count_spoken_words_skips_cues_dividers_and_speakers(self) -> None:
        sample = (
            "HOST: Welcome back [SMILE] to the **show**!\n"
            "---\n"
            "***\n"
            "[PAUSE 2s]\n"
            "GUEST: Thanks for having me — truly.\n"
            "SPEAKER 1: Don't forget step **one** and **two**.\n"
        )
        # Spoken: Welcome back to the show! (5) + Thanks for having me truly. (5) + Don't forget step one and two. (6) = 16
        self.assertEqual(scripts_store.count_spoken_words(sample), 16)
        self.assertEqual(scripts_store.count_spoken_words(""), 0)
        self.assertEqual(scripts_store.count_spoken_words("---\n[PAUSE 3s]\nHOST:   "), 0)

    def test_crud_lifecycle_and_atomic_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(paths, "user_data_dir", return_value=Path(tmp)):
                self.assertEqual(scripts_store.list_scripts(), [])

                s1 = scripts_store.create_script({
                    "title": "  Intro  ",
                    "folder": "YouTube",
                    "tags": ["tech", "Tech", "opener"],
                    "body": "HOST: Hello [SMILE] world.\r\n\r\nLine two.",
                })
                self.assertRegex(s1["id"], r"^[a-f0-9]{32}$")
                self.assertEqual(s1["title"], "Intro")
                self.assertEqual(s1["folder"], "YouTube")
                self.assertEqual(s1["tags"], ["tech", "opener"])
                self.assertEqual(s1["wordCount"], 4)
                self.assertNotIn("\r", s1["body"])

                s2 = scripts_store.create_script({
                    "title": "",
                    "body": "Second script body",
                })
                self.assertEqual(s2["title"], "Untitled script")

                # Update s1 so it becomes newest; list summaries must omit body.
                updated = scripts_store.update_script(s1["id"], {
                    "body": "HOST: Updated script has five words.",
                    "tags": ["updated"],
                })
                self.assertIsNotNone(updated)
                assert updated is not None
                self.assertEqual(updated["title"], "Intro")
                self.assertEqual(updated["tags"], ["updated"])
                self.assertEqual(updated["wordCount"], 5)
                self.assertGreater(updated["updatedAt"], s1["updatedAt"])

                summaries = scripts_store.list_scripts()
                self.assertEqual([s["id"] for s in summaries], [s1["id"], s2["id"]])
                for summary in summaries:
                    self.assertNotIn("body", summary)

                fetched = scripts_store.get_script(s1["id"])
                self.assertEqual(fetched, updated)

                self.assertTrue(scripts_store.delete_script(s1["id"]))
                self.assertFalse(scripts_store.delete_script(s1["id"]))
                self.assertIsNone(scripts_store.get_script(s1["id"]))

                # No leftover temp files
                self.assertEqual(list((Path(tmp) / "scripts").glob(".script-*.tmp")), [])

    def test_validation_and_path_traversal_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(paths, "user_data_dir", return_value=Path(tmp)):
                for bad_id in ("", "../etc/passwd", "a" * 31, "A" * 32, "g" * 32, "a" * 32 + "/x"):
                    with self.subTest(bad_id=bad_id):
                        with self.assertRaises(ValueError):
                            scripts_store.get_script(bad_id)
                        with self.assertRaises(ValueError):
                            scripts_store.update_script(bad_id, {"title": "x"})
                        with self.assertRaises(ValueError):
                            scripts_store.delete_script(bad_id)

                with self.assertRaises(ValueError):
                    scripts_store.create_script({"title": "x" * 121})
                with self.assertRaises(ValueError):
                    scripts_store.create_script({"folder": "f" * 61})
                with self.assertRaises(ValueError):
                    scripts_store.create_script({"tags": [f"t{i}" for i in range(11)]})
                with self.assertRaises(ValueError):
                    scripts_store.create_script({"tags": ["a" * 31]})
                with self.assertRaises(ValueError):
                    scripts_store.create_script({"body": "b" * (scripts_store.MAX_BODY_CHARS + 1)})
                with self.assertRaises(ValueError):
                    scripts_store.create_script({"title": 123})
                with self.assertRaises(ValueError):
                    scripts_store.create_script({"tags": "not-a-list"})

    def test_max_scripts_limit_enforced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(paths, "user_data_dir", return_value=Path(tmp)):
                sdir = Path(tmp) / "scripts"
                sdir.mkdir(parents=True, exist_ok=True)
                for i in range(scripts_store.MAX_SCRIPTS):
                    (sdir / f"{i:032x}.json").write_text("{}", encoding="utf-8")
                with self.assertRaises(ValueError):
                    scripts_store.create_script({"title": "One too many"})

    def test_permission_error_graceful_on_reads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(paths, "user_data_dir", return_value=Path(tmp)):
                with patch.object(Path, "is_dir", side_effect=PermissionError("denied")):
                    self.assertEqual(scripts_store.list_scripts(), [])
                with patch.object(Path, "is_file", side_effect=PermissionError("denied")):
                    self.assertIsNone(scripts_store.get_script("a" * 32))

    def test_import_txt_and_md_normalizes_and_preserves_markup(self) -> None:
        raw = "\ufeffHOST: Hello **world**\r\n\r\n\r\n\r\n[PAUSE 2s]\r\n---\r\nGoodbye.".encode("utf-8")
        parsed = scripts_store.parse_imported_script("../dir/My_Episode.md", raw)
        self.assertEqual(parsed["format"], "md")
        self.assertEqual(parsed["title"], "My_Episode")
        self.assertEqual(parsed["body"], "HOST: Hello **world**\n\n[PAUSE 2s]\n---\nGoodbye.")

        txt = scripts_store.parse_imported_script("notes.txt", b"Line 1\r\n\r\n\r\nLine 2")
        self.assertEqual(txt["format"], "txt")
        self.assertEqual(txt["body"], "Line 1\n\nLine 2")

    def test_import_srt_strips_indices_timestamps_and_basic_tags(self) -> None:
        srt = (
            "1\n"
            "00:00:00,000 --> 00:00:02,500\n"
            "<i>Welcome back</i> to Pace.\n\n"
            "2\n"
            "00:00:02,600 --> 00:00:05,000\n"
            "Today we test local subtitle imports.\n\n"
            "3\n"
            "00:00:05,100 --> 00:00:07,000\n"
            "HOST: Let's dive right in!\n"
        ).encode("utf-8")
        parsed = scripts_store.parse_imported_script("captions.srt", srt)
        self.assertEqual(parsed["format"], "srt")
        self.assertEqual(parsed["title"], "captions")
        self.assertNotIn("-->", parsed["body"])
        self.assertNotIn("<i>", parsed["body"])
        self.assertIn("Welcome back to Pace. Today we test local subtitle imports.", parsed["body"])
        self.assertIn("\n\nHOST: Let's dive right in!", parsed["body"])

    def test_import_docx_valid_and_security_guards(self) -> None:
        ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        valid_xml = (
            f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<w:document xmlns:w="{ns}"><w:body>'
            f"<w:p><w:r><w:t>First paragraph.</w:t></w:r></w:p>"
            f"<w:p><w:r><w:t>Second</w:t></w:r><w:r><w:tab/><w:t>line</w:t><w:br/><w:t>after break.</w:t></w:r></w:p>"
            f"</w:body></w:document>"
        )
        docx_bytes = _make_docx(valid_xml)
        parsed = scripts_store.parse_imported_script("talk.docx", docx_bytes)
        self.assertEqual(parsed["format"], "docx")
        self.assertEqual(parsed["title"], "talk")
        self.assertEqual(parsed["body"], "First paragraph.\n\nSecond\tline\nafter break.")

        # XXE / DOCTYPE rejected
        xxe_xml = f'<!DOCTYPE foo [<!ENTITY xxe "boom">]><w:document xmlns:w="{ns}"><w:body><w:p><w:r><w:t>&xxe;</w:t></w:r></w:p></w:body></w:document>'
        with self.assertRaises(ValueError):
            scripts_store.parse_imported_script("evil.docx", _make_docx(xxe_xml))

        # Invalid zip rejected
        with self.assertRaises(ValueError):
            scripts_store.parse_imported_script("bad.docx", b"not a zip")

        # Missing word/document.xml rejected
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("other.xml", b"<x/>")
        with self.assertRaises(ValueError):
            scripts_store.parse_imported_script("missing.docx", buf.getvalue())

        # Too many entries rejected
        extras = {f"extra/{i}.txt": b"x" for i in range(scripts_store.MAX_DOCX_ENTRIES)}
        with self.assertRaises(ValueError):
            scripts_store.parse_imported_script("many.docx", _make_docx(valid_xml, extra_entries=extras))

        # Zip bomb compression ratio rejected (>50x and >64KB)
        bomb_xml = f'<w:document xmlns:w="{ns}"><w:body><w:p><w:r><w:t>{"A" * 200_000}</w:t></w:r></w:p></w:body></w:document>'
        with self.assertRaises(ValueError):
            scripts_store.parse_imported_script("bomb.docx", _make_docx(bomb_xml))

        # Unsupported extension and oversized raw upload rejected
        with self.assertRaises(ValueError):
            scripts_store.parse_imported_script("script.exe", b"MZ")
        with self.assertRaises(ValueError):
            scripts_store.parse_imported_script("huge.txt", b"a" * (scripts_store.MAX_IMPORT_BYTES + 1))

    def test_import_pdf_and_folders_lifecycle(self) -> None:
        pdf_bytes = _make_simple_pdf("Hello from a PDF script")
        parsed = scripts_store.parse_imported_script("deck.pdf", pdf_bytes)
        self.assertEqual(parsed["format"], "pdf")
        self.assertEqual(parsed["title"], "deck")
        self.assertIn("Hello from a PDF script", parsed["body"])

        with self.assertRaises(ValueError):
            scripts_store.parse_imported_script("fake.pdf", b"not a pdf")

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(paths, "user_data_dir", return_value=Path(tmp)):
                self.assertEqual(scripts_store.list_folders(), [])
                folders = scripts_store.create_folder("Podcasts")
                self.assertEqual(folders, ["Podcasts"])
                # Case-insensitive dedup
                self.assertEqual(scripts_store.create_folder("podcasts"), ["Podcasts"])
                with self.assertRaises(ValueError):
                    scripts_store.create_folder("bad/name")

                s1 = scripts_store.create_script({"title": "Ep 1", "folder": "Podcasts", "body": "Hi there"})
                renamed = scripts_store.rename_folder("Podcasts", "Shows")
                self.assertEqual(renamed, ["Shows"])
                self.assertEqual(scripts_store.get_script(s1["id"])["folder"], "Shows")

                after_del = scripts_store.delete_folder("Shows")
                self.assertEqual(after_del, [])
                self.assertEqual(scripts_store.get_script(s1["id"])["folder"], "")


class ScriptsHttpApiTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_no_model = os.environ.get("PACE_NO_MODEL")
        os.environ["PACE_NO_MODEL"] = "1"
        self._patch = patch.object(paths, "user_data_dir", return_value=Path(self._tmp.name))
        self._patch.start()
        self._stop = asyncio.Event()
        ready = asyncio.Event()
        info: dict = {}

        def on_ready(origin: str, port: int) -> None:
            info["origin"] = origin
            info["port"] = port
            ready.set()

        self._task = asyncio.create_task(
            server.run_server("127.0.0.1", 0, stop_event=self._stop, ready_cb=on_ready)
        )
        await asyncio.wait_for(ready.wait(), 10.0)
        self.origin = info["origin"]
        self.port = info["port"]

    async def asyncTearDown(self) -> None:
        self._stop.set()
        await asyncio.wait_for(self._task, 5.0)
        self._patch.stop()
        self._tmp.cleanup()
        if self._old_no_model is None:
            os.environ.pop("PACE_NO_MODEL", None)
        else:
            os.environ["PACE_NO_MODEL"] = self._old_no_model

    async def test_scripts_http_crud_and_import(self) -> None:
        json_hdrs = {
            "Origin": self.origin,
            "Content-Type": "application/json; charset=utf-8",
        }

        # Empty list
        st, hdrs, raw = await asyncio.to_thread(_http_req, "127.0.0.1", self.port, "GET", "/api/scripts")
        self.assertEqual(st, 200)
        self.assertNotIn("server", hdrs)
        self.assertEqual(hdrs.get("content-security-policy"), "default-src 'none'; frame-ancestors 'none'")
        self.assertEqual(json.loads(raw), {"scripts": [], "folders": []})

        # Create folder via HTTP
        f_payload = json.dumps({"name": "Interviews"}).encode("utf-8")
        st, _, raw = await asyncio.to_thread(_http_req, "127.0.0.1", self.port, "POST", "/api/scripts/folders", f_payload, json_hdrs)
        self.assertEqual(st, 201)
        self.assertEqual(json.loads(raw)["folders"], ["Interviews"])

        # Import .pdf via HTTP
        pdf_b64 = base64.b64encode(_make_simple_pdf("PDF via HTTP")).decode("ascii")
        pdf_imp = json.dumps({"filename": "slides.pdf", "contentBase64": pdf_b64}).encode("utf-8")
        st, _, raw = await asyncio.to_thread(_http_req, "127.0.0.1", self.port, "POST", "/api/scripts/import", pdf_imp, json_hdrs)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["format"], "pdf")
        self.assertIn("PDF via HTTP", json.loads(raw)["body"])

        # Delete folder via HTTP
        d_payload = json.dumps({"name": "Interviews"}).encode("utf-8")
        st, _, raw = await asyncio.to_thread(_http_req, "127.0.0.1", self.port, "DELETE", "/api/scripts/folders", d_payload, json_hdrs)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["folders"], [])

        # Create
        payload = json.dumps({"title": "Launch Video", "folder": "YT", "body": "HOST: Hello [PAUSE 1s] world"}).encode("utf-8")
        st, _, raw = await asyncio.to_thread(_http_req, "127.0.0.1", self.port, "POST", "/api/scripts", payload, json_hdrs)
        self.assertEqual(st, 201)
        created = json.loads(raw)
        sid = created["id"]
        self.assertEqual(created["wordCount"], 2)

        # Read full
        st, _, raw = await asyncio.to_thread(_http_req, "127.0.0.1", self.port, "GET", f"/api/scripts/{sid}")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["body"], "HOST: Hello [PAUSE 1s] world")

        # Update
        upd_payload = json.dumps({"title": "Launch Video v2", "body": "Three spoken words"}).encode("utf-8")
        st, _, raw = await asyncio.to_thread(_http_req, "127.0.0.1", self.port, "PUT", f"/api/scripts/{sid}", upd_payload, json_hdrs)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["wordCount"], 3)

        # Import .srt
        srt_b64 = base64.b64encode(b"1\n00:00:00,000 --> 00:00:01,000\nImported line.\n").decode("ascii")
        imp_payload = json.dumps({"filename": "demo.srt", "contentBase64": srt_b64}).encode("utf-8")
        st, _, raw = await asyncio.to_thread(_http_req, "127.0.0.1", self.port, "POST", "/api/scripts/import", imp_payload, json_hdrs)
        self.assertEqual(st, 200)
        imp = json.loads(raw)
        self.assertTrue(imp["ok"])
        self.assertEqual(imp["format"], "srt")
        self.assertEqual(imp["body"], "Imported line.")

        # Delete
        st, _, raw = await asyncio.to_thread(_http_req, "127.0.0.1", self.port, "DELETE", f"/api/scripts/{sid}", None, {"Origin": self.origin})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw), {"ok": True, "id": sid})

        # Missing after delete
        st, _, _ = await asyncio.to_thread(_http_req, "127.0.0.1", self.port, "GET", f"/api/scripts/{sid}")
        self.assertEqual(st, 404)

    async def test_scripts_http_security_guards(self) -> None:
        valid_body = json.dumps({"title": "Test", "body": "hi"}).encode("utf-8")

        # Missing Origin on POST rejected with 403
        st, _, _ = await asyncio.to_thread(
            _http_req, "127.0.0.1", self.port, "POST", "/api/scripts", valid_body,
            {"Content-Type": "application/json"},
        )
        self.assertEqual(st, 403)

        # Wrong Origin on POST rejected with 403
        st, _, _ = await asyncio.to_thread(
            _http_req, "127.0.0.1", self.port, "POST", "/api/scripts", valid_body,
            {"Origin": "http://evil.example", "Content-Type": "application/json"},
        )
        self.assertEqual(st, 403)

        # Wrong Host rejected with 403
        st, _, _ = await asyncio.to_thread(
            _http_req, "127.0.0.1", self.port, "GET", "/api/scripts", None,
            {"Host": f"evil.example:{self.port}"},
        )
        self.assertEqual(st, 403)

        # Wrong Content-Type rejected with 415
        st, _, _ = await asyncio.to_thread(
            _http_req, "127.0.0.1", self.port, "POST", "/api/scripts", valid_body,
            {"Origin": self.origin, "Content-Type": "text/plain"},
        )
        self.assertEqual(st, 415)

        # Bad ID rejected with 400
        st, _, _ = await asyncio.to_thread(_http_req, "127.0.0.1", self.port, "GET", "/api/scripts/not-a-valid-id")
        self.assertEqual(st, 400)

        # Wrong method on /api/scripts/import rejected with 405
        st, hdrs, _ = await asyncio.to_thread(_http_req, "127.0.0.1", self.port, "GET", "/api/scripts/import")
        self.assertEqual(st, 405)
        self.assertEqual(hdrs.get("allow"), "POST")

        # Oversized body (>512 KB) on POST /api/scripts rejected with 413
        big_body = b"{" + b"a" * (server.MAX_SCRIPT_BODY_BYTES + 100) + b"}"
        st, _, _ = await asyncio.to_thread(
            _http_req, "127.0.0.1", self.port, "POST", "/api/scripts", big_body,
            {"Origin": self.origin, "Content-Type": "application/json"},
        )
        self.assertEqual(st, 413)

        # Invalid base64 on /api/scripts/import rejected with 400
        bad_imp = json.dumps({"filename": "x.txt", "contentBase64": "!!!not-base64!!!"}).encode("utf-8")
        st, _, _ = await asyncio.to_thread(
            _http_req, "127.0.0.1", self.port, "POST", "/api/scripts/import", bad_imp,
            {"Origin": self.origin, "Content-Type": "application/json"},
        )
        self.assertEqual(st, 400)

        # Transfer-Encoding: chunked rejected with 411
        st, _, _ = await asyncio.to_thread(
            _http_req, "127.0.0.1", self.port, "POST", "/api/scripts", b"2\r\n{}\r\n0\r\n\r\n",
            {"Origin": self.origin, "Content-Type": "application/json", "Transfer-Encoding": "chunked"},
        )
        self.assertEqual(st, 411)


if __name__ == "__main__":
    unittest.main()
