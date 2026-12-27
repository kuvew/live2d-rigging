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

from test_creation import EXPRESSIONS, EYELID_PARAMS, write_fixture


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
            self.assertEqual((report["expressions"], report["motions"], report["physics"]), (16, 3, 1))
            self.assertEqual(report["eye_closure"], "separate")
            self.assertEqual(len(report["poses"]), 24)
            names = [p["name"].casefold().removeprefix("expression ") for p in report["poses"]]
            self.assertEqual(names.count("neutral"), 1)
            self.assertEqual(len(set(names)), len(names))
            self.assertEqual(tuple(name for name in names if name in EXPRESSIONS), EXPRESSIONS)
            for pose in report["poses"]:
                self.assertNotRegex(pose["name"], r"(?i)blink|wink")
                self.assertFalse(EYELID_PARAMS.intersection(pose["params"]))
                self.assertEqual(set(pose["iris_opacity"]), {"L", "R"})
                self.assertTrue(all(v > .99 for v in pose["iris_opacity"].values()), pose["name"])
            self.assertFalse(any(p["flipped_triangles"] for p in report["poses"]))
            self.assertIsNone(report["core_sha256"])
            self.assertIn("editor", report["export_notices"])
            self.assertEqual(report["source_sha256"], hashlib.sha256(original).hexdigest())
            html = (out/"Preview.html").read_text("utf-8")
            self.assertNotRegex(html, r"""(?i)<input\b[^>]*\bid=["']blink["']""")
            data = json.loads(html.split('<script id="rig" type="application/json">', 1)[1].split("</script>", 1)[0])
            self.assertEqual(tuple(e["id"] for e in data["expressions"]), EXPRESSIONS)
            self.assertFalse(EYELID_PARAMS.intersection(p["id"] for p in data["params"]))
            package = out/"Demo-Runtime.zip"
            before = package.read_bytes()
            with zipfile.ZipFile(package) as archive:
                self.assertCountEqual(archive.namelist(), report["checksums"])
                model = json.loads(archive.read("Demo.model3.json"))
                groups = {g["Name"]: g["Ids"] for g in model["Groups"]}
                self.assertNotIn("EyeBlink", groups)
                self.assertEqual(groups["LipSync"], ["ParamMouthOpenY"])
                refs = model["FileReferences"]
                self.assertEqual(tuple(e["Name"] for e in refs["Expressions"]), EXPRESSIONS)
                for expression in refs["Expressions"]:
                    entries = json.loads(archive.read(expression["File"]))["Parameters"]
                    self.assertFalse(EYELID_PARAMS.intersection(e["Id"] for e in entries))
                for motions in refs["Motions"].values():
                    for motion in motions:
                        curves = json.loads(archive.read(motion["File"]))["Curves"]
                        self.assertFalse(EYELID_PARAMS.intersection(c["Id"] for c in curves))
                for name, expected in report["checksums"].items():
                    self.assertEqual(hashlib.sha256(archive.read(name)).hexdigest(), expected)
                    self.assertEqual(archive.read(name), (out/"Runtime"/name).read_bytes())
            again = subprocess.run(command, env=env, capture_output=True, timeout=90)
            self.assertNotEqual(again.returncode, 0)
            self.assertIn(b"Previous versions are never overwritten", again.stderr + again.stdout)
            self.assertEqual(package.read_bytes(), before)
            self.assertEqual(image.read_bytes(), original)
