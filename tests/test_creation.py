"""Offline creation tests. Use --fixture <new-dir> to exercise the complete exporter separately."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image, ImageDraw
from psd_tools import PSDImage

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from artwork import read_art
from gallery import check_rig
from puppet import build_scene


EXPRESSIONS = (
    "neutral", "smile", "gleeful", "smug", "tsundere", "angry", "sulk", "surprised",
    "deadpan", "shy", "thinking", "curious", "excited", "sad", "awkward", "nervous",
)
EYELID_PARAMS = {"ParamEyeLOpen", "ParamEyeROpen", "ParamEyeLSmile", "ParamEyeRSmile"}


def write_fixture(folder):
    """Generate a tiny, synthetic RGBA test pattern with known facial landmarks."""
    folder.mkdir(parents=True, exist_ok=False)
    image = Image.new("RGBA", (256, 288))
    draw = ImageDraw.Draw(image)
    skin, hair, ink = "#ffdbbd", "#3b4168", "#2d2336"
    draw.ellipse((32, 14, 224, 198), fill=hair)
    draw.rounded_rectangle((104, 172, 152, 235), radius=19, fill=skin)
    draw.rounded_rectangle((49, 212, 207, 313), radius=48, fill="#3bb7b0")
    draw.polygon([(98, 212), (128, 240), (158, 212)], fill=skin)
    draw.ellipse((48, 35, 208, 201), fill=skin)
    draw.pieslice((42, 15, 215, 124), 180, 360, fill=hair)
    lock = [[37, 68], [61, 68], [59, 146], [46, 184], [37, 143]]
    draw.polygon([tuple(p) for p in lock], fill=hair)
    draw.line([(51, 76), (51, 138), (46, 163)], fill="#7776ab", width=3)
    eyes = []
    for x in (93, 163):
        draw.line([(x-16, 89), (x-6, 85), (x+9, 85), (x+16, 88)], fill=ink, width=3)
        draw.ellipse((x-18, 101, x+18, 125), fill="#f5edf0", outline=ink, width=2)
        draw.ellipse((x-8, 103, x+8, 123), fill="#20658f")
        draw.ellipse((x-4, 107, x+4, 119), fill=ink)
        draw.ellipse((x-5, 106, x-2, 109), fill="white")
        eyes.append({"box": [x-23, 96, x+23, 131], "iris": [x-9, 103, x+10, 124],
                     "brow": [x-21, 81, x+21, 93]})
    draw.line([(115, 157), (124, 159), (132, 159), (141, 157)], fill="#933d44", width=2)
    plan = {"name": "Demo", "canvas": list(image.size), "head": [32, 14, 225, 202],
            "eyes": eyes, "mouth": [111, 152, 146, 165], "locks": [lock]}
    path = folder / "art.png"
    image.save(path)
    (folder / "plan.json").write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    return path, plan


class CreationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="rig-test-")
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.image, cls.plan = write_fixture(cls.root / "input")
        cls.build = cls.root / "build"
        cls.rig, cls.stats = build_scene(cls.image, cls.plan, cls.build, cls.root / "source", cls.root / "qa")
        cls.nodes = {n["name"]: n for n in cls.rig["nodes"]}
        cls.defaults = {p["id"]: p["def"] for p in cls.rig["params"]}

    def test_neutral_pose_and_psd(self):
        rig = json.loads((self.build / "rig.json").read_text(encoding="utf-8"))
        check_rig(rig)
        self.assertEqual(rig, self.rig)
        self.assertLess(self.stats["neutral_mae"], .005)
        with Image.open(self.root / "qa" / "neutral.png") as neutral:
            self.assertEqual(neutral.size, tuple(self.plan["canvas"]))
            self.assertEqual(neutral.getpixel((0, 0))[3], 0)
        psd = PSDImage.open(self.root / "source" / "Demo.psd")
        layers = [layer for layer in psd.descendants() if not layer.is_group()]
        expected = {"Body", "Head", "Lips", "Cavity", "Lock1"}
        expected.update(part + side for side in "RL" for part in ("Rim", "Open", "Iris", "Brow"))
        self.assertCountEqual([layer.name for layer in layers], expected)
        self.assertEqual(self.nodes.keys(), expected)
        self.assertEqual({layer.name for layer in layers if not layer.visible}, {"Cavity"})

    def test_atlas_matches_source_tiles(self):
        page, = self.rig["pages"]
        with Image.open(self.build / page["file"]) as atlas:
            self.assertEqual(atlas.mode, "RGBA")
            self.assertEqual(atlas.size, (page["w"], page["h"]))
            self.assertEqual(atlas.width, atlas.height)
            self.assertIn(atlas.width, (512, 1024, 2048))
            used = np.zeros((atlas.height, atlas.width), dtype=bool)
            for n in self.nodes.values():
                with self.subTest(mesh=n["id"]):
                    x, y = n["ax"], n["ay"]
                    right, bottom = x + n["w"], y + n["h"]
                    uv = np.array(n["uv"]).reshape(-1, 2)
                    self.assertTrue(((uv >= 0) & (uv <= 1)).all())
                    np.testing.assert_allclose(uv.min(axis=0) * atlas.width, [x, y], atol=.001)
                    np.testing.assert_allclose(uv.max(axis=0) * atlas.width, [right, bottom], atol=.001)
                    self.assertFalse(used[y:bottom, x:right].any())
                    used[y:bottom, x:right] = True
                    tile = atlas.crop((x, y, right, bottom))
                    self.assertIsNotNone(tile.getchannel("A").getbbox())
                    data = self.build / "tiles" / (n["id"] + ".rgba")
                    self.assertEqual(tile.tobytes(), data.read_bytes())

    def test_parameters_affect_mesh_or_warp(self):
        # Compare forms with all but one axis held fixed. A named axis can still be inert.
        active = set()
        params = {p["id"]: p for p in self.rig["params"]}
        for item in self.rig["warps"] + self.rig["nodes"]:
            for i, axis in enumerate(item["axes"]):
                p = params[axis["id"]]
                self.assertTrue(all(p["min"] <= v <= p["max"] for v in axis["keys"]), p["id"])
                states = {}
                for cell in item["cells"]:
                    addr = cell["at"]
                    other = tuple(addr[:i] + addr[i+1:])
                    state = (cell.get("p", cell.get("d")), cell.get("opacity"))
                    if states.setdefault(other, state) != state:
                        active.add(axis["id"])
                        break
        self.assertEqual(active, self.defaults.keys())
        self.assertTrue({"ParamAngleX", "ParamAngleY", "ParamAngleZ", "ParamBodyAngleX",
                         "ParamBreath", "ParamEyeBallX", "ParamEyeBallY", "ParamHairFront",
                         "ParamMouthOpenY", "ParamMouthForm"} <= active)

    def keyform(self, name, **pose):
        node = self.nodes[name]
        values = self.defaults | {"Param" + k: v for k, v in pose.items()}
        address = [a["keys"].index(values[a["id"]]) for a in node["axes"]]
        return next(c for c in node["cells"] if c["at"] == address)

    def test_open_eyes_gaze_and_lipsync(self):
        self.assertFalse(EYELID_PARAMS.intersection(self.defaults))
        for side in "RL":
            self.assertEqual(self.nodes["Iris" + side]["masks"], ["ArtMeshOpen" + side])
            for part in ("Rim", "Open", "Iris"):
                node = self.nodes[part + side]
                self.assertEqual(node["alpha"], 1)
                self.assertTrue(all(c.get("opacity", 1) == 1 for c in node["cells"]), node["id"])
            for axis in ("EyeBallX", "EyeBallY"):
                left = self.keyform("Iris" + side, **{axis: -1})
                right = self.keyform("Iris" + side, **{axis: 1})
                self.assertNotEqual(left["d"], right["d"], (side, axis))
        self.assertEqual(self.keyform("Lips", MouthOpenY=1)["opacity"], 0)
        self.assertEqual(self.keyform("Cavity", MouthOpenY=1)["opacity"], 1)
        roles = {r["id"]: set(r["ids"]) for r in self.rig["roles"]}
        self.assertNotIn("EyeBlink", roles)
        self.assertEqual(roles["LipSync"], {"ParamMouthOpenY"})

    def test_expression_order_ranges_and_distinct_poses(self):
        expressions = self.rig["expressions"]
        self.assertEqual(tuple(e["id"] for e in expressions), EXPRESSIONS)
        params = {p["id"]: p for p in self.rig["params"]}
        seen = {}
        for expression in expressions:
            name = expression["id"]
            pose = self.defaults.copy()
            for entry in expression["values"]:
                key, value = entry["id"], entry["v"]
                self.assertIn(key, params, name)
                old = pose[key]
                pose[key] = {"ADD": old + value, "MULTIPLY": old * value, "OVERWRITE": value}[entry["mode"]]
                self.assertTrue(params[key]["min"] <= pose[key] <= params[key]["max"], (name, key, pose[key]))
            if name == "neutral":
                self.assertEqual(pose, self.defaults)
            # Explicit zeroes and omitted defaults must produce the same signature.
            signature = tuple(round(pose[key], 6) for key in sorted(params))
            self.assertNotIn(signature, seen, f"{name} duplicates {seen.get(signature)}")
            seen[signature] = name

    def test_physics_and_performance(self):
        physics = self.rig["physics"]
        self.assertTrue(physics)
        for group in physics:
            self.assertTrue(group["inputs"] and group["outputs"] and group["segments"])
            for channel in group["inputs"] + group["outputs"]:
                self.assertIn(channel["id"], self.defaults)
            for channel in group["outputs"]:
                self.assertIn(channel["vertex"], range(1, len(group["segments"]) + 1))
        self.assertIn("ParamHairFront", {o["id"] for g in physics for o in g["outputs"]})
        self.assertIn("ParamHairFront", {axis["id"] for axis in self.nodes["Lock1"]["axes"]})
        params = {p["id"]: p for p in self.rig["params"]}
        self.assertCountEqual([clip["id"] for clip in self.rig["motions"]], ["Idle", "Nod", "Talk"])
        for clip in self.rig["motions"]:
            self.assertTrue(clip["curves"])
            for curve in clip["curves"]:
                key = curve["id"]
                self.assertNotIn(key, EYELID_PARAMS)
                self.assertIn(key, params)
                for frame in curve["frames"]:
                    value = frame[1]
                    self.assertTrue(params[key]["min"] <= value <= params[key]["max"], (clip["id"], key, value))

    def test_opaque_input_with_solid_background(self):
        with Image.open(self.image) as src:
            rgb = Image.new("RGB", src.size, "#e4f8ed")
            rgb.paste(src, mask=src.getchannel("A"))
        for ext in ("png", "jpg", "webp"):
            with self.subTest(ext=ext):
                image = self.root / ("portrait." + ext)
                rgb.save(image, quality=95)
                _, _, _, art, _ = read_art(image, self.plan)
                self.assertEqual(art[0, 0, 3], 0)
                self.assertEqual(art[115, 93, 3], 255)
                self.assertEqual(art[-1, 128, 3], 255)

    def test_large_image_with_preview_landmarks(self):
        path = self.root / "large.png"
        with Image.open(self.image) as src:
            src.resize((2048, 2304), Image.Resampling.NEAREST).save(path)
        _, _, slots, pixels, pieces = read_art(path, self.plan)
        self.assertEqual(pixels.shape[:2], (1800, 1600))
        self.assertEqual(len(pieces), len(self.rig["nodes"]))
        np.testing.assert_allclose(slots[0], np.array(self.plan["eyes"][0]["box"]) * 6.25, atol=.51)

    def test_reject_malformed_plan(self):
        left, right = self.plan["eyes"]
        for label, change in [
            ("unsafe name", {"name": "../invalid"}),
            ("reserved name", {"name": "NUL"}),
            ("wrong canvas", {"canvas": [512, 288]}),
            ("eye count", {"eyes": [left]}),
            ("reversed eyes", {"eyes": [right, left]}),
            ("iris outside eye", {"eyes": [left | {"iris": [0, 0, 12, 15]}, right]}),
            ("blocked iris", {"eyes": [left | {"aperture": [[72, 98], [78, 102], [76, 119]]}, right]}),
            ("reversed mouth", {"mouth": [140, 161, 120, 166]}),
            ("hair across eye", {"locks": [[[69, 100], [100, 100], [80, 128]]]}),
            ("duplicate hair", {"locks": self.plan["locks"] * 2}),
        ]:
            with self.subTest(label=label), self.assertRaises(ValueError):
                read_art(self.image, self.plan | change)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--fixture"]:
        if len(sys.argv) != 3:
            sys.exit("Usage: test_creation.py --fixture <new-dir>")
        write_fixture(Path(sys.argv[2]))
    else:
        unittest.main()
