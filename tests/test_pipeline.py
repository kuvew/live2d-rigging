"""Opt in to a full Windows export using LIVE2D_TEST_CACHE and no downloads."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from test_creation import write_fixture


@unittest.skipUnless(sys.platform == "win32" and os.getenv("LIVE2D_TEST_CACHE"),
                     "Run bootstrap.ps1 -Prepare and set LIVE2D_TEST_CACHE to enable")
class PipelineTests(unittest.TestCase):
    def test_offline_export_and_no_overwrite(self):
        script = Path(__file__).resolve().parents[1]/"scripts"/"bootstrap.ps1"
        with tempfile.TemporaryDirectory(prefix="offline rig ") as temp:
            root = Path(temp)
            image, _ = write_fixture(root/"原圖")
            original = image.read_bytes()
            out = root/"作品"
            command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(script),
                       "-Cache", os.environ["LIVE2D_TEST_CACHE"], "-Offline",
                       "-Image", str(image), "-Plan", str(image.with_name("plan.json")), "-Out", str(out)]
            env = os.environ.copy()
            env.pop("CUBISM_CORE_JS", None)
            subprocess.run(command, check=True, env=env, timeout=720)
            for path in ["Source/Demo.psd", "Source/Demo.cmo3", "Source/Demo.can3", "Preview.html",
                         "Source/landmarks.json", "QA/poses.png", "QA/neutral.png", "QA/difference.png"]:
                self.assertGreater((out/path).stat().st_size, 0, path)
            report = json.loads((out/"QA"/"report.json").read_text("utf-8"))
            self.assertEqual((report["expressions"], report["motions"], report["physics"]), (6, 3, 1))
            self.assertEqual(len(report["poses"]), 16)
            self.assertFalse(any(p["flipped_triangles"] for p in report["poses"]))
            self.assertIsNone(report["core_sha256"])
            self.assertIn("editor", report["export_notices"])
            self.assertEqual(report["source_sha256"], hashlib.sha256(original).hexdigest())
            package = out/"Demo-Runtime.zip"
            before = package.read_bytes()
            with zipfile.ZipFile(package) as archive:
                self.assertCountEqual(archive.namelist(), report["checksums"])
                for name, expected in report["checksums"].items():
                    self.assertEqual(hashlib.sha256(archive.read(name)).hexdigest(), expected)
                    self.assertEqual(archive.read(name), (out/"Runtime"/name).read_bytes())
            again = subprocess.run(command, env=env, capture_output=True, timeout=90)
            self.assertNotEqual(again.returncode, 0)
            self.assertIn(b"Previous versions are never overwritten", again.stderr + again.stdout)
            self.assertEqual(package.read_bytes(), before)
            self.assertEqual(image.read_bytes(), original)
