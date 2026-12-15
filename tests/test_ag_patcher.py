import hashlib
import io
import json
import mmap
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ag_patcher import cli, engine, fs_ops, versions

X64_MGR_DISP8 = b"\x90" * 8 + b"\x80\x78\x08\x00\x74\x06\x48\x8b\x44\x24\x18\x48\x89\x40\x60" + b"\x90" * 8
X64_MGR_DISP32 = b"\x90" * 8 + b"\x80\x78\x08\x00\x74\x0a\x48\x8b\x8c\x24\x88\x00\x00\x00\x48\x89\x48\x60" + b"\x90" * 8
ARM64_MGR_W4 = b"\x00" * 8 + b"\x64\x20\x40\x39\x04\x01\x00\x36\x01\x00\x00\x91\x64\x14\x06\xa9" + b"\x00" * 8

X64_CLI_NOP = b"\x90" * 8 + b"\x48\x85\xc0\x0f\x84\x10\x00\x00\x00\x80\x78\x08\x00\x0f\x1f\x40\x00\x0f\x85\x02\x00\x00\x00" + b"\x90" * 8
X64_CLI_ELIG_ERR = (
    b"\x49\x3b\x66\x10\x0f\x86\x82\x03\x00\x00\x55\x48\x89\xe5\x48\x83\xec\x78"
    b"\x48\x85\xc0\x0f\x84\x6b\x03\x00\x00\x48\x8b\x48\x30\x90\x48\x85\xc9"
    b"\x0f\x84\x5d\x03\x00\x00"
)

IDE_ORIG = "a;resetIsTierGCPTos(),this.auth.isGoogleInternal&&x();"
EXT_MODERN = (
    'function f(a){/*targetPathOverride:1*/"[INSTALL] Initializing update check.";'
    'let t=a!=null?a:getPath(),d=(0,p.dirname)(t);return t;}'
)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_manager_variants_roundtrip(self):
        for blob in (X64_MGR_DISP8, X64_MGR_DISP32, ARM64_MGR_W4):
            out, st, _ = engine.transform_manager(blob)
            self.assertEqual(st, "unpatched")
            self.assertEqual(len(out), len(blob))
            out2, st2, _ = engine.transform_manager(out)
            self.assertEqual(st2, "patched")
            self.assertEqual(out2, out)

    def test_cli_1531_nop_and_elig_err(self):
        blob = X64_CLI_NOP + b"\xcc" * 16 + X64_CLI_ELIG_ERR
        out, st, names = engine.transform_cli(blob)
        self.assertEqual(st, "unpatched")
        self.assertEqual(len(names), 2)
        self.assertEqual(len(out), len(blob))
        _, st2, _ = engine.transform_cli(out)
        self.assertEqual(st2, "patched")

    def test_ide_patch_and_restore_cycle(self):
        app = self.root / "IDE" / "resources" / "app"
        main_js = app / "out" / "main.js"
        loader = app / "extensions" / "agy" / "vscode" / "extension.js"
        agy = self.root / "agy.exe"
        for p in (main_js, loader, agy):
            p.parent.mkdir(parents=True, exist_ok=True)
        main_js.write_text(IDE_ORIG, encoding="utf-8")
        loader.write_text(EXT_MODERN, encoding="utf-8")
        backend_blob = X64_MGR_DISP32 + X64_CLI_NOP + X64_CLI_ELIG_ERR
        agy.write_bytes(backend_blob)
        (app / "product.json").write_text('{"ideVersion":"2.10.0"}', encoding="utf-8")

        with patch("ag_patcher.locate.find_gemini_agy_binary", return_value=agy), \
             patch("ag_patcher.fs_ops.running_processes_under", return_value=[]), \
             patch("ag_patcher.fs_ops.clear_ide_cache"):
            st = engine.patch_target("ide", str(app))
            self.assertEqual(st.status, "patched")
            self.assertEqual(st.version, "2.10.0")
            self.assertEqual(set(st.components.values()), {"patched"})

            st_restored = engine.restore_target("ide", str(app))
            self.assertEqual(st_restored.status, "unpatched")
            self.assertEqual(main_js.read_text(encoding="utf-8"), IDE_ORIG)
            self.assertEqual(loader.read_text(encoding="utf-8"), EXT_MODERN)
            self.assertEqual(agy.read_bytes(), backend_blob)

    def test_running_ide_blocks_patch(self):
        app = self.root / "IDE" / "resources" / "app"
        main_js = app / "out" / "main.js"
        main_js.parent.mkdir(parents=True)
        main_js.write_text(IDE_ORIG, encoding="utf-8")
        with patch("ag_patcher.fs_ops.running_processes_under", return_value=["Antigravity IDE.exe"]):
            with self.assertRaises(RuntimeError):
                engine.patch_target("ide", str(app))
        self.assertFalse(Path(str(main_js) + ".bak").exists())

    def test_cli_json_check(self):
        mgr = self.root / "language_server.exe"
        mgr.write_bytes(X64_MGR_DISP32)
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            rc = cli.main(["check", "--target", "manager", "--path", str(mgr), "--json"])
        self.assertEqual(rc, 1)
        data = json.loads(buf.getvalue())
        self.assertEqual(data[0]["status"], "unpatched")

    def test_mmap_scan_and_empty_file_guard(self):
        mgr = self.root / "language_server.exe"
        mgr.write_bytes(X64_MGR_DISP32)
        with open(mgr, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            st, hits = engine.scan_manager(mm)
            self.assertEqual(st, "unpatched")
            self.assertEqual(len(hits), 1)
        empty = self.root / "empty.exe"
        empty.write_bytes(b"")
        st_empty, names_empty = engine._check_binary(empty, engine.scan_manager)
        self.assertEqual(st_empty, "unsupported")
        self.assertEqual(names_empty, [])

    def test_versions_changelog_and_release_parsing(self):
        html = (
            '<a href="#rel-hub-2.40.0"></a><a href="#rel-hub-2.41.1"></a>'
            '<a href="#rel-cli-1.5.30"></a><a href="#rel-ide-2.10.0"></a>'
        )
        parsed = versions.parse_google_changelog(html)
        self.assertEqual(parsed, {"manager": "2.41.1", "cli": "1.5.30", "ide": "2.10.0"})
        self.assertEqual(versions.compare_versions("2.40.0", "2.41.1"), "outdated")
        self.assertEqual(versions.compare_versions("2.10.0", "2.10.0"), "latest")
        self.assertEqual(versions.compare_versions("2.11.0", "2.10.0"), "ahead")

        rel = versions.parse_github_release({
            "tag_name": "v2.1.0",
            "html_url": "https://example.com/rel",
            "body": "sha256: " + ("a" * 64),
            "assets": [{"name": "AGPatcher.exe", "browser_download_url": "https://example.com/AGPatcher.exe"}],
        })
        self.assertEqual(rel.version, "2.1.0")
        self.assertEqual(rel.sha256, "a" * 64)

    def test_download_sha256_verification(self):
        payload = b"MZ-test-binary"
        good_sha = hashlib.sha256(payload).hexdigest()
        bad_info = versions.ReleaseInfo("2.1.0", "v2.1.0", "", "https://example.com/a.exe", "AGPatcher.exe", "0" * 64, None)
        good_info = versions.ReleaseInfo("2.1.0", "v2.1.0", "", "https://example.com/a.exe", "AGPatcher.exe", good_sha, None)

        class _FakeResp(io.BytesIO):
            def __enter__(self):
                return self
            def __exit__(self, *args):
                self.close()

        with patch("urllib.request.urlopen", side_effect=lambda *a, **kw: _FakeResp(payload)):
            with self.assertRaises(ValueError):
                versions.download_and_verify_asset(bad_info)
            out = versions.download_and_verify_asset(good_info)
            try:
                self.assertEqual(out.read_bytes(), payload)
            finally:
                out.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
