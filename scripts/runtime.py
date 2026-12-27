"""Audit Cubism exports, compare texture-only revisions, or stage an exact local delivery."""
from __future__ import annotations
import argparse
import copy
import hashlib
import json
import shutil
import sys
from pathlib import Path, PureWindowsPath


def read_json(p):
    return Path(p).read_text(encoding="utf-8-sig")


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for part in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(part)
    return h.hexdigest()


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


class Runtime:
    """Index by logical slot, so changing the export basename does not hide a regression."""
    def __init__(self, path):
        self.path = Path(path).resolve(strict=True)
        self.root = self.path.parent
        self.spec = json.loads(read_json(self.path))
        require(self.spec["Version"] == 3, "Expected model3 version 3")
        self.normal = copy.deepcopy(self.spec)
        refs = self.normal["FileReferences"]
        self.files = {}
        self.fs = {}
        self.warnings = []
        self.known = {"Moc", "Textures", "DisplayInfo", "Physics", "Pose", "UserData", "Expressions", "Motions"}
        extra = set(refs) - self.known
        if extra:
            self.warnings.append("Unrecognized FileReferences keys: " + ", ".join(sorted(extra)))
        self.extra = extra
        self.add(refs, "Moc", "Moc")
        with self.fs["Moc"].open("rb") as binary:
            require(binary.read(4) == b"MOC3", "Invalid moc3 signature")
        tex = refs["Textures"]
        require(isinstance(tex, list) and tex, "Expected one or more textures")
        for i in range(len(tex)):
            self.add(tex, i, f"Texture/{i}")
        for k in ("DisplayInfo", "Physics", "Pose", "UserData"):
            if k in refs:
                self.add(refs, k, k)
        self.expressions = []
        names = set()
        for i, entry in enumerate(refs.get("Expressions", [])):
            key = f"Expression/{i}"
            name = entry["Name"]
            require(isinstance(name, str) and name.strip() and name not in names, f"Duplicate or empty expression {name!r}")
            names.add(name)
            self.add(entry, "File", key)
            data = json.loads(read_json(self.fs[key]))
            require(isinstance(data["Parameters"], list), f"Bad expression {name}")
            self.expressions.append((name, data["Parameters"]))
        for group, motions in refs.get("Motions", {}).items():
            for i, entry in enumerate(motions):
                key = f"Motion/{group}/{i}"
                self.add(entry, "File", key)
                if entry.get("Sound"):
                    self.add(entry, "Sound", key + "/Sound")
        groups = self.spec.get("Groups", [])
        for group in groups:
            if group.get("Name") in ("EyeBlink", "LipSync") and not group.get("Ids"):
                self.warnings.append(f"{group['Name']} has no IDs. Check whether the player uses its own mapping.")
        if not self.expressions:
            self.warnings.append("No expressions referenced here. Check the actual player manifest or use custom poses.")
        self.index = {"model": self.path.name, "model_sha256": digest(self.path), "files": self.files, "groups": groups,
                      "expressions": [x[0] for x in self.expressions], "warnings": self.warnings}

    def add(self, obj, field, slot):
        s = obj[field]
        require(isinstance(s, str) and s.strip() and not PureWindowsPath(s).anchor and
                "\\" not in s and ".." not in s.split("/") and ":" not in s and "\x00" not in s,
                f"{slot}: use a contained local relative path, got {s!r}")
        raw = self.root / s
        p = raw.resolve(strict=True)
        require(p.is_relative_to(self.root) and p.is_file() and p.stat().st_size > 0 and p != self.path,
                f"{slot}: missing, empty, or outside runtime: {s}")
        if raw.parts != p.parts:
            self.warnings.append(f"{s}: check reference case or local symlink")
        if s.lower().endswith(".json"):
            json.loads(read_json(p))
        file = {"path": s, "bytes": p.stat().st_size, "sha256": digest(p)}
        if slot.startswith("Texture/"):
            from PIL import Image
            with Image.open(p) as im:
                im.load()
                file["size"] = list(im.size)
                if "A" not in im.getbands() and "transparency" not in im.info:
                    self.warnings.append(f"{s}: no alpha channel")
        self.fs[slot] = p
        self.files[slot] = file
        obj[field] = slot


def texture_delta(a, b, index, drawables, tolerance):
    """Count exact RGBA changes, and thresholded premultiplied RGBA changes per UV footprint."""
    import numpy as np
    from PIL import Image, ImageDraw
    with Image.open(a) as before, Image.open(b) as after:
        require(before.size == after.size, "Atlas dimensions changed")
        width, height = before.size
        diff = np.zeros((height, width), dtype=bool)
        total = 0
        for top in range(0, height, 128):
            box = (0, top, width, min(height, top + 128))
            x, y = [np.asarray(img.crop(box).convert("RGBA"), dtype=np.int32) for img in (before, after)]
            total += int((x != y).any(-1).sum())
            rgb = np.abs(x[..., :3]*x[..., 3:] - y[..., :3]*y[..., 3:]).max(-1)
            diff[top:box[3]] = (rgb > tolerance * 255) | (np.abs(x[..., 3]-y[..., 3]) > tolerance)
    result = {"rgba_changed": total, "visible_delta_gt_threshold": int(diff.sum())}
    if diff.any():
        rows = np.flatnonzero(diff.any(axis=1))
        cols = np.flatnonzero(diff.any(axis=0))
        result["bbox_xyxy_exclusive"] = [int(cols[0]), int(rows[0]), int(cols[-1]+1), int(rows[-1]+1)]
    if drawables is not None:
        covered = np.zeros_like(diff)
        owners = {}
        for d in drawables:
            if d["texture"] != index:
                continue
            uv = np.asarray(d["uv"]).reshape(-1, 2)
            tx = np.c_[uv[:, 0] * width, (1 - uv[:, 1]) * height]
            mask = Image.new("L", (width, height), 0)
            polygons = ImageDraw.Draw(mask)
            for tri in np.asarray(d["indices"], dtype=int).reshape(-1, 3):
                polygons.polygon([tuple(tx[i]) for i in tri], fill=1)
            hit = diff & (np.asarray(mask) != 0)
            if hit.any():
                owners[d["id"]] = int(hit.sum())
                covered |= hit
        result["approximate_uv_hits"] = owners
        result["outside_uv"] = int((diff & ~covered).sum())
    return result


def compare(old, new, args):
    slots = sorted(set(old.files) | set(new.files))
    changed = [k for k in slots if old.files.get(k, {}).get("sha256") != new.files.get(k, {}).get("sha256")]
    problems = []
    if old.normal != new.normal:
        problems.append("Manifest structure, settings, or reference roles changed")
    if old.extra or new.extra:
        problems.append("Unverified file reference keys")
    for k in changed:
        if not k.startswith("Texture/"):
            problems.append(f"{k} changed")
        elif old.files.get(k, {}).get("size") != new.files.get(k, {}).get("size"):
            problems.append(f"{k} missing or resized")
    out = {"baseline": old.path.name, "changed_slots": changed, "texture_only_violations": problems,
           "threshold": args.threshold, "atlases": {}}
    drawables = None
    if args.dump:
        dump = json.loads(read_json(args.dump))
        require(dump["moc_sha256"] == new.files["Moc"]["sha256"], "UV dump belongs to another moc3")
        drawables = dump["drawables"]
    for k in changed:
        if k.startswith("Texture/") and k in old.files and k in new.files and old.files[k]["size"] == new.files[k]["size"]:
            out["atlases"][k] = texture_delta(old.fs[k], new.fs[k], int(k.split("/")[1]), drawables, args.threshold)
    return out


def package(rt, target):
    require(not rt.extra, "Review custom file references before packaging")
    require(not any(f["path"].casefold() == "asset-checksums.json" for f in rt.files.values()), "Reserved manifest filename")
    dest = Path(target).resolve()
    require(not dest.is_relative_to(rt.root), "Choose a new folder outside the source runtime")
    dest.mkdir(parents=True, exist_ok=False)
    files = {rt.path.name: rt.path}
    files.update({info["path"]: rt.fs[key] for key, info in rt.files.items()})
    for rel, source in files.items():
        to = dest / rel
        to.parent.mkdir(exist_ok=True, parents=True)
        with to.open("xb") as output, source.open("rb") as stream:
            shutil.copyfileobj(stream, output)
    require(Runtime(dest / rt.path.name).index == rt.index, "Delivery verification failed")
    with (dest / "asset-checksums.json").open("x", encoding="utf-8") as fp:
        json.dump(rt.index, fp, ensure_ascii=False, indent=2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model")
    parser.add_argument("--compare", metavar="OLD_MODEL")
    parser.add_argument("--texture-only", action="store_true", help="fail if any non-texture payload, setting or atlas dimension differs")
    parser.add_argument("--dump", help="new pose dump for approximate UV attribution")
    parser.add_argument("--threshold", type=int, default=2)
    parser.add_argument("--package", help="fresh output directory, exact copies of referenced runtime assets")
    parser.add_argument("--report", help="new JSON file, otherwise stdout")
    args = parser.parse_args()
    require(0 <= args.threshold <= 255, "Threshold must be 0..255")
    require(args.compare or not (args.texture_only or args.dump), "--texture-only and --dump require --compare")
    rt = Runtime(args.model)
    summary = dict(rt.index)
    blocked = False
    if args.compare:
        summary["comparison"] = compare(Runtime(args.compare), rt, args)
        blocked = args.texture_only and bool(summary["comparison"]["texture_only_violations"])
    text = json.dumps(summary, indent=2, ensure_ascii=False)
    if args.report:
        with Path(args.report).open("x", encoding="utf-8") as fp:
            fp.write(text + "\n")
        print(f"{len(rt.files)} references, {len(rt.expressions)} expressions, {len(rt.warnings)} warnings: {args.report}")
    else:
        print(text)
    require(not blocked, "Texture-only check failed: see comparison.texture_only_violations")
    if args.package:
        package(rt, args.package)


if __name__ == "__main__":
    try:
        main()
    except (OSError, TypeError, ValueError, KeyError, IndexError, ImportError) as exc:
        sys.exit(f"Audit stopped: {exc}")
