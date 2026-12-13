"""Smoke tests for the open-source GammaOS H700 repository."""
from __future__ import annotations

import py_compile
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


class OpenSourceRepoSmokeTests(unittest.TestCase):
    def test_all_python_files_compile(self) -> None:
        py_files = sorted(ROOT.rglob("*.py"))
        self.assertGreater(len(py_files), 35)
        for path in py_files:
            py_compile.compile(str(path), doraise=True)

    def test_no_preinstalled_binaries_present(self) -> None:
        forbidden_suffixes = {
            ".apk", ".idsig", ".img", ".so", ".bin", ".nca", ".keys",
            ".iso", ".chd", ".wbfs", ".xci", ".nsp", ".tar.gz", ".tar.xz", ".zip", ".7z",
        }
        offenders = [
            str(p.relative_to(ROOT))
            for p in ROOT.rglob("*")
            if p.is_file() and any(p.name.lower().endswith(ext) for ext in forbidden_suffixes)
        ]
        self.assertEqual(offenders, [], f"Found unexpected binary/preinstalled files: {offenders}")

    def test_core_modules_import_and_cli_help(self) -> None:
        import h700_common
        import h700_paths
        from lib import boot_tools, ext4_reader

        self.assertEqual(len(h700_common.ALL_MODELS), 12)
        self.assertTrue(callable(boot_tools.parse_boot_v2))
        self.assertTrue(callable(ext4_reader.Ext4))
        self.assertEqual(h700_paths.ROOT, ROOT)

        res = subprocess.run(
            [sys.executable, "-X", "utf8", str(SCRIPTS / "build_h700_image.py"), "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--edition", res.stdout)
        self.assertIn("--tier", res.stdout)


if __name__ == "__main__":
    unittest.main()
