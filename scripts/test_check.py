"""Rust compiler diagnostics use UTF-8 even on Windows' legacy text locale."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import check


class FeatureSelectionTests(unittest.TestCase):
    def test_older_compilers_are_rejected(self):
        for version in ["1.85.0", "1.86.0", "1.94.0"]:
            with self.subTest(version=version):
                with self.assertRaisesRegex(ValueError, "Rust 1.95"):
                    check.feature_selection("release: " + version)

    def test_wasm_msrv_and_stable_cover_all_features(self):
        for release in ["1.95.0", "1.100.0", "1.101.0-nightly"]:
            with self.subTest(release=release):
                flags, configurations, wasm = check.feature_selection("release: " + release)
                self.assertEqual(flags, ["--all-features"])
                self.assertEqual(len(configurations), 12)
                self.assertIn("wasm", configurations)
                self.assertTrue(wasm)

    def test_native_only_is_explicit_even_on_new_compiler(self):
        flags, configurations, wasm = check.feature_selection("release: 1.100.0", native_only=True)
        self.assertNotIn("--all-features", flags)
        self.assertNotIn("wasm", configurations)
        self.assertFalse(wasm)

    def test_unrecognized_rustc_output_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "release version"):
            check.feature_selection("not a compiler version")


class EncodingTests(unittest.TestCase):
    def test_capture_uses_compiler_encoding_not_windows_locale(self):
        code = "import sys; sys.stdout.buffer.write('接口'.encode('utf-8'))"
        with patch("locale.getencoding", return_value="cp1252"):
            self.assertEqual(check.run(sys.executable, "-c", code, capture=True), "接口")

    def test_compile_fail_reads_non_ascii_diagnostic(self):
        real_run = subprocess.run

        def compiler(command, **kwargs):
            manifest = Path(command[command.index("--manifest-path") + 1])
            self.assertEqual(manifest.with_name("Cargo.lock").read_bytes(), lock)
            self.assertIn("--offline", command)
            code = "import sys; sys.stdout.buffer.write('字段: unsupported field'.encode('utf-8')); sys.exit(1)"
            return real_run([sys.executable, "-c", code], **kwargs)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            lock = b"version = 4\n"
            (root / "Cargo.lock").write_bytes(lock)
            fixtures = root / "tests/ui"
            fixtures.mkdir(parents=True)
            (fixtures / "unicode.rs").write_text("// error: unsupported field\nfn main() {}\n", encoding="utf-8")
            with patch.object(check, "ROOT", root), patch("locale.getencoding", return_value="cp1252"), patch.object(check.subprocess, "run", side_effect=compiler):
                self.assertEqual(check.compile_fail(), 1)


class CompileFailLockTests(unittest.TestCase):
    def test_macro_and_core_fixtures_refresh_the_exact_root_git_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for relative in ("crates/zplugin-macros/tests/ui/async_method.rs", "tests/ui/task_borrow_lifetime.rs"):
                fixture = root / relative
                fixture.parent.mkdir(parents=True, exist_ok=True)
                fixture.write_text("// error: expected UI diagnostic\nfn main() {}\n", encoding="utf-8")
            observed = []

            def compiler(command, **kwargs):
                self.assertEqual(command[:3], ["cargo", "check", "--offline"])
                manifest = Path(command[command.index("--manifest-path") + 1])
                observed.append((manifest.parent / "Cargo.lock").read_bytes())
                return subprocess.CompletedProcess(command, 101, "expected UI diagnostic")

            with patch.object(check, "ROOT", root), patch.object(check.subprocess, "run", side_effect=compiler):
                for revision in ("a" * 40, "b" * 40):
                    lock = ('version = 4\r\n[[package]]\r\nname = "zsys"\r\nversion = "0.1.2"\r\n'
                            'source = "git+https://github.com/LIghtJUNction/zsys.git#' + revision + '"\r\n').encode()
                    (root / "Cargo.lock").write_bytes(lock)
                    self.assertEqual(check.compile_fail(), 2)
                    self.assertEqual(observed[-2:], [lock, lock])
                    self.assertEqual((root / "Cargo.lock").read_bytes(), lock)
                    # A later invocation must replace an old derived lock, even
                    # when the same toolchain/fixture directory is reused.
                    case_lock = root / "target" / ("ui-case-" + check.LABEL) / "Cargo.lock"
                    case_lock.write_bytes(b"stale fixture lock from a previous run\n")


if __name__ == "__main__":
    unittest.main()
