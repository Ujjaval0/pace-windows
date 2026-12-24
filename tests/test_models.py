"""Unit and HTTP integration tests for app.models and /api/models* endpoints."""

from __future__ import annotations

import asyncio
import hashlib
import http.client
import io
import json
import os
import stat
import sys
import tarfile
import tempfile
import unittest
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import models, paths, server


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


def _create_fake_model_files(target: Path, *, bundled: bool = False) -> None:
    target.mkdir(parents=True, exist_ok=True)
    if bundled:
        (target / paths.MODEL_TOKENS).write_text("<blk> 0\n", encoding="utf-8")
        (target / paths.MODEL_ENCODER).write_bytes(b"enc")
        (target / paths.MODEL_DECODER).write_bytes(b"dec")
        (target / paths.MODEL_JOINER).write_bytes(b"joi")
    else:
        (target / "tokens.txt").write_text("<blk> 0\n", encoding="utf-8")
        (target / "encoder-epoch-1.int8.onnx").write_bytes(b"enc")
        (target / "decoder-epoch-1.onnx").write_bytes(b"dec")
        (target / "joiner-epoch-1.int8.onnx").write_bytes(b"joi")


class ModelsUnitTest(unittest.TestCase):
    def test_manifest_integrity_no_fake_hashes_or_urls(self) -> None:
        self.assertIn("en", models.LANGUAGE_PACKS)
        en = models.LANGUAGE_PACKS["en"]
        self.assertTrue(en["bundled"])
        self.assertEqual(en["modelName"], paths.MODEL_NAME)
        self.assertTrue(en["sha256Pinned"])
        self.assertEqual(len(en["fileSha256"]), 4)
        for digest in en["fileSha256"].values():
            self.assertRegex(digest, r"^[0-9A-F]{64}$")

        for pid, pack in models.LANGUAGE_PACKS.items():
            if pid == "en":
                continue
            self.assertFalse(pack["bundled"])
            # Optional packs must NOT ship fake unverified hashes or URLs
            if not pack["sha256Pinned"]:
                self.assertIsNone(pack["sha256"])
                self.assertIsNone(pack["downloadUrl"])

    def test_rejects_unknown_and_traversal_pack_ids(self) -> None:
        for bad in ("", "../en", "en/../fr", "unknown", None, 123):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    models.select_pack(bad)  # type: ignore[arg-type]
                with self.assertRaises(ValueError):
                    models.install_pack(bad)  # type: ignore[arg-type]
                with self.assertRaises(ValueError):
                    models.remove_pack(bad)  # type: ignore[arg-type]

    def test_select_fallback_atomic_save_and_remove(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            bundle_dir = Path(tmp) / "bundled_en"
            _create_fake_model_files(bundle_dir, bundled=True)

            with patch.object(paths, "user_data_dir", return_value=data_dir), \
                 patch.object(paths, "model_dir", return_value=bundle_dir):
                models.set_loaded_pack_id("en")

                # Uninstalled pack cannot be selected
                with self.assertRaises(ValueError):
                    models.select_pack("fr")

                # Manually install optional pack 'fr'
                fr_dir = data_dir / "models" / "fr"
                _create_fake_model_files(fr_dir)

                sel = models.select_pack("fr")
                self.assertEqual(sel, {"ok": True, "activeId": "fr", "restartRequired": True})
                self.assertEqual(list(data_dir.glob(".model-cfg-*.tmp")), [])

                # Active resolution picks 'fr'
                pid, pdir, files = models.resolve_active_model_dir()
                self.assertEqual(pid, "fr")
                self.assertEqual(pdir, fr_dir)
                self.assertIsNotNone(files)

                # Cannot remove bundled English
                with self.assertRaises(ValueError):
                    models.remove_pack("en")

                # Removing active 'fr' reverts activeId back to 'en'
                rem = models.remove_pack("fr")
                self.assertEqual(rem, {"ok": True, "id": "fr", "activeId": "en"})
                pid2, pdir2, _ = models.resolve_active_model_dir()
                self.assertEqual(pid2, "en")
                self.assertEqual(pdir2, bundle_dir)

                # Corrupt/stale config pointing to missing 'de' falls back to 'en'
                (data_dir / "model_config.json").write_text('{"activeId":"de"}', encoding="utf-8")
                pid3, pdir3, _ = models.resolve_active_model_dir()
                self.assertEqual(pid3, "en")
                self.assertEqual(pdir3, bundle_dir)

    def test_permission_error_falls_back_to_bundled_en(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle_dir = Path(tmp) / "bundled_en"
            _create_fake_model_files(bundle_dir, bundled=True)
            with patch.object(paths, "model_dir", return_value=bundle_dir), \
                 patch.object(paths, "model_config_path", side_effect=PermissionError("denied")):
                pid, pdir, files = models.resolve_active_model_dir()
                self.assertEqual(pid, "en")
                self.assertEqual(pdir, bundle_dir)
                self.assertIsNotNone(files)

    def test_unpinned_install_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "SHA-256 pin required"):
            models.install_pack("fr")

    def test_download_url_allowlist_and_redirect_guard(self) -> None:
        self.assertTrue(
            models._validate_download_url("https://github.com/k2-fsa/sherpa-onnx/releases/download/v1/model.tar.bz2")
        )
        self.assertTrue(
            models._validate_download_url("https://huggingface.co/csukuangfj/model/resolve/main/a.onnx")
        )
        self.assertTrue(
            models._validate_download_url("https://objects.githubusercontent.com/abc/model.zip")
        )
        for bad_url in (
            "http://github.com/k2-fsa/model.zip",
            "https://evil.example/model.zip",
            "https://user:pass@github.com/model.zip",
            "https://github.com:8443/model.zip",
            "file:///etc/passwd",
        ):
            with self.subTest(bad_url=bad_url):
                with self.assertRaises(ValueError):
                    models._validate_download_url(bad_url)

        handler = models._SafeRedirectHandler()
        fake_req = urllib.request.Request("https://github.com/k2-fsa/model.zip")
        with self.assertRaises(ValueError):
            handler.redirect_request(fake_req, None, 302, "Found", {}, "https://evil.example/bad.zip")

    def test_download_verified_archive_rejects_sha256_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "model.zip"
            fake_resp = MagicMock()
            fake_resp.__enter__.return_value = fake_resp
            fake_resp.geturl.return_value = "https://github.com/k2-fsa/model.zip"
            fake_resp.read.side_effect = [b"actual-data", b""]

            fake_opener = MagicMock()
            fake_opener.open.return_value = fake_resp

            wrong_hash = "0" * 64
            with patch.object(models.urllib.request, "build_opener", return_value=fake_opener):
                with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                    models._download_verified_archive("https://github.com/k2-fsa/model.zip", wrong_hash, dest)
            self.assertFalse(dest.exists())

            good_hash = hashlib.sha256(b"actual-data").hexdigest()
            fake_resp.read.side_effect = [b"actual-data", b""]
            with patch.object(models.urllib.request, "build_opener", return_value=fake_opener):
                models._download_verified_archive("https://github.com/k2-fsa/model.zip", good_hash, dest)
            self.assertEqual(dest.read_bytes(), b"actual-data")

    def test_safe_extract_zip_and_tar_reject_traversal_and_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "out"

            # Valid zip
            good_zip = root / "good.zip"
            with zipfile.ZipFile(good_zip, "w") as zf:
                zf.writestr("sub/tokens.txt", b"ok")
            models.safe_extract_tar_or_zip(good_zip, out)
            self.assertEqual((out / "sub" / "tokens.txt").read_bytes(), b"ok")

            # Zip-slip rejected
            slip_zip = root / "slip.zip"
            with zipfile.ZipFile(slip_zip, "w") as zf:
                zf.writestr("../escape.txt", b"evil")
            with self.assertRaises(ValueError):
                models.safe_extract_tar_or_zip(slip_zip, root / "out_slip")

            # Zip absolute path rejected
            abs_zip = root / "abs.zip"
            with zipfile.ZipFile(abs_zip, "w") as zf:
                zf.writestr("C:/evil.txt", b"evil")
            with self.assertRaises(ValueError):
                models.safe_extract_tar_or_zip(abs_zip, root / "out_abs")

            # Zip symlink rejected
            sym_zip = root / "sym.zip"
            with zipfile.ZipFile(sym_zip, "w") as zf:
                info = zipfile.ZipInfo("link.txt")
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                zf.writestr(info, b"/etc/passwd")
            with self.assertRaises(ValueError):
                models.safe_extract_tar_or_zip(sym_zip, root / "out_sym")

            # Tar symlink rejected
            sym_tar = root / "sym.tar.gz"
            with tarfile.open(sym_tar, "w:gz") as tf:
                ti = tarfile.TarInfo("evil_link")
                ti.type = tarfile.SYMTYPE
                ti.linkname = "/etc/passwd"
                tf.addfile(ti)
            with self.assertRaises(ValueError):
                models.safe_extract_tar_or_zip(sym_tar, root / "out_tar_sym")

            # Tar max bytes cap enforced
            big_tar = root / "big.tar.gz"
            payload = b"x" * 2048
            with tarfile.open(big_tar, "w:gz") as tf:
                ti = tarfile.TarInfo("tokens.txt")
                ti.size = len(payload)
                tf.addfile(ti, io.BytesIO(payload))
            with self.assertRaises(ValueError):
                models.safe_extract_tar_or_zip(big_tar, root / "out_big", max_bytes=1024)


class ModelsHttpApiTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_no_model = os.environ.get("PACE_NO_MODEL")
        os.environ["PACE_NO_MODEL"] = "1"
        self._p1 = patch.object(paths, "user_data_dir", return_value=Path(self._tmp.name) / "data")
        self._p2 = patch.object(paths, "model_dir", return_value=Path(self._tmp.name) / "bundled_en")
        self._p1.start()
        self._p2.start()
        _create_fake_model_files(Path(self._tmp.name) / "bundled_en", bundled=True)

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
        self._p1.stop()
        self._p2.stop()
        self._tmp.cleanup()
        if self._old_no_model is None:
            os.environ.pop("PACE_NO_MODEL", None)
        else:
            os.environ["PACE_NO_MODEL"] = self._old_no_model

    async def test_models_http_endpoints_and_guards(self) -> None:
        json_hdrs = {"Origin": self.origin, "Content-Type": "application/json"}

        # GET /api/models
        st, hdrs, raw = await asyncio.to_thread(_http_req, "127.0.0.1", self.port, "GET", "/api/models")
        self.assertEqual(st, 200)
        self.assertNotIn("server", hdrs)
        self.assertEqual(hdrs.get("content-security-policy"), "default-src 'none'; frame-ancestors 'none'")
        listing = json.loads(raw)
        self.assertEqual(listing["activeId"], "en")
        ids = [p["id"] for p in listing["packs"]]
        self.assertIn("en", ids)
        self.assertIn("fr", ids)

        # POST /api/models/install rejects unpinned pack cleanly with 400
        st, _, raw = await asyncio.to_thread(
            _http_req, "127.0.0.1", self.port, "POST", "/api/models/install",
            json.dumps({"id": "fr"}).encode("utf-8"), json_hdrs,
        )
        self.assertEqual(st, 400)
        body = json.loads(raw)
        self.assertFalse(body["ok"])
        self.assertIn("SHA-256", body["error"])

        # Missing Origin rejected with 403
        st, _, _ = await asyncio.to_thread(
            _http_req, "127.0.0.1", self.port, "POST", "/api/models/select",
            json.dumps({"id": "en"}).encode("utf-8"), {"Content-Type": "application/json"},
        )
        self.assertEqual(st, 403)

        # DELETE /api/models/en rejected with 400
        st, _, _ = await asyncio.to_thread(
            _http_req, "127.0.0.1", self.port, "DELETE", "/api/models/en",
            None, {"Origin": self.origin},
        )
        self.assertEqual(st, 400)

        # Wrong method on /api/models returns 405
        st, hdrs, _ = await asyncio.to_thread(
            _http_req, "127.0.0.1", self.port, "POST", "/api/models", b"{}", json_hdrs
        )
        self.assertEqual(st, 405)
        self.assertEqual(hdrs.get("allow"), "GET, HEAD")

        # Oversized body (>4 KB) on /api/models/select returns 413
        big = b'{"id":"' + b"a" * (server.MAX_MODEL_BODY_BYTES + 200) + b'"}'
        st, _, _ = await asyncio.to_thread(
            _http_req, "127.0.0.1", self.port, "POST", "/api/models/select", big, json_hdrs
        )
        self.assertEqual(st, 413)

        # Select installed optional pack 'es', then DELETE it
        _create_fake_model_files(Path(self._tmp.name) / "data" / "models" / "es")
        st, _, raw = await asyncio.to_thread(
            _http_req, "127.0.0.1", self.port, "POST", "/api/models/select",
            json.dumps({"id": "es"}).encode("utf-8"), json_hdrs,
        )
        self.assertEqual(st, 200)
        sel = json.loads(raw)
        self.assertEqual(sel["activeId"], "es")
        self.assertTrue(sel["restartRequired"])

        st, _, raw = await asyncio.to_thread(
            _http_req, "127.0.0.1", self.port, "DELETE", "/api/models/es",
            None, {"Origin": self.origin},
        )
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["activeId"], "en")


if __name__ == "__main__":
    unittest.main()
