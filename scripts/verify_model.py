"""Cross-check an authored puppet and its export. Sample static poses with or without Core."""
from __future__ import annotations

import argparse
import itertools
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import preview
import raster
from runtime import Runtime, digest, read_json, require


def same(actual, expected, label):
    a, b = np.asarray(actual, float), np.asarray(expected, float)
    require(a.shape == b.shape and np.isfinite(a).all() and np.allclose(a, b, atol=1e-5),
            f"{label} differs from the source rig")


def audit_motion(motion, clip, params):
    meta, curves = motion["Meta"], motion["Curves"]
    label = clip["id"]
    require(meta["CurveCount"] == len(curves) == len(clip["curves"]) and meta["Loop"] == clip["loop"],
            f"Motion metadata mismatch: {label}")
    same([meta["Duration"], meta["FadeInTime"], meta["FadeOutTime"]],
         [clip["duration"], clip["fadeIn"], clip["fadeOut"]], label)
    segments, points = 0, 0
    for curve, expected in zip(curves, clip["curves"]):
        key = curve["Id"]
        require(curve["Target"] == "Parameter" and key in params and key == expected["id"],
                f"Invalid curve target: {label}/{key}")
        frames = expected["frames"]
        series = list(frames[0][:2])
        points += 1
        for prev, frame in zip(frames, frames[1:]):
            t, value, *controls = frame
            require(len(controls) in (0, 4) and 0 <= prev[0] < t <= clip["duration"] + 1e-5,
                    f"Invalid motion keys: {label}/{key}")
            series.extend([int(bool(controls)), *controls, t, value])
            segments += 1
            points += 1 + len(controls) // 2
        same(curve["Segments"], series, f"Motion {label}/{key}")
    require((segments, points) == (meta["TotalSegmentCount"], meta["TotalPointCount"]),
            f"Segment or point count mismatch: {label}")
    return len(curves)


def audit_physics(physics, groups, params):
    sets = physics["PhysicsSettings"]
    require(physics["Meta"]["PhysicsSettingCount"] == len(sets) == len(groups), "Physics count mismatch")
    for key, field in (("TotalInputCount", "Input"), ("TotalOutputCount", "Output"), ("VertexCount", "Vertices")):
        require(physics["Meta"][key] == sum(len(obj[field]) for obj in sets), f"Physics {key} mismatch")
    for obj, group in zip(sets, groups):
        require(obj["Id"] == group["id"], "Physics group mismatch")
        for field, role in (("Input", "Source"), ("Output", "Destination")):
            for port, source in zip(obj[field], group[field.lower() + "s"], strict=True):
                key = port[role]["Id"]
                require(port[role]["Target"] == "Parameter" and key in params and key == source["id"]
                        and port["Type"].upper() == source["source"] and port["Reflect"] == source["reflect"],
                        f"Invalid physics binding: {key}")
                same(port["Weight"], source["weight"], f"Physics weight {key}")
                if field == "Output":
                    require(0 < port["VertexIndex"] == source["vertex"] < len(obj["Vertices"]),
                            f"Invalid physics vertex: {key}")
                    same(port["Scale"], source["scale"], f"Physics scale {key}")
        for actual, expected in zip(obj["Vertices"][1:], group["segments"], strict=True):
            same([actual[k] for k in ("Radius", "Mobility", "Delay", "Acceleration")],
                 [expected[k] for k in ("length", "mobility", "delay", "acceleration")], "Physics segment")


def audit(rt, build, rig, params):
    def read(slot):
        return json.loads(read_json(rt.fs[slot]))

    refs = rt.spec["FileReferences"]
    ids = [row["Id"] for row in read("DisplayInfo")["Parameters"]]
    require(len(ids) == len(params) == len(rig["params"]) and set(ids) == set(params),
            "Parameter IDs differ between rig and display information")
    for role in rig["roles"]:
        require(set(role["ids"]) <= set(params) and any(
            g["Name"] == role["id"] and g["Target"] == "Parameter" and g["Ids"] == role["ids"]
            for g in rt.spec["Groups"]), f"Parameter group mismatch: {role['id']}")
    require(len(refs["Textures"]) == len(rig["pages"]), "Missing texture page")
    for i, page in enumerate(rig["pages"]):
        src = (build / page["file"]).resolve(strict=True)
        texture = rt.files[f"Texture/{i}"]
        require(src.is_relative_to(build) and digest(src) == texture["sha256"]
                and texture["size"] == [page["w"], page["h"]], f"Atlas {i} changed after build")
    for i, ((name, entries), expr) in enumerate(zip(rt.expressions, rig["expressions"], strict=True)):
        require(name == expr["id"], f"Unexpected expression {name}")
        data = read(f"Expression/{i}")
        same([data["FadeInTime"], data["FadeOutTime"]], [expr["fadeIn"], expr["fadeOut"]], name)
        for item, authored in zip(entries, expr["values"], strict=True):
            require(item["Id"] == authored["id"] and item["Id"] in params
                    and item.get("Blend", "Add").upper() == authored["mode"],
                    f"Invalid expression binding: {name}/{item['Id']}")
            same(item["Value"], authored["v"], f"Expression {name}/{item['Id']}")
    counts = {}
    curves = 0
    for clip in rig["motions"]:
        group = clip["group"]
        index = counts.get(group, 0)
        counts[group] = index + 1
        curves += audit_motion(read(f"Motion/{group}/{index}"), clip, params)
    require(counts == {key: len(val) for key, val in refs["Motions"].items()}, "Motion groups differ")
    if rig["physics"] or "Physics" in refs:
        audit_physics(read("Physics"), rig["physics"], params)
    manifest = rt.root / "asset-checksums.json"
    if manifest.is_file():
        saved = json.loads(read_json(manifest))
        require(saved["model_sha256"] == rt.index["model_sha256"] and saved["files"] == rt.files,
                "Runtime assets differ from their checksums")
    return curves


def pose_list(rt, params, warnings):
    samples = [
        ("Neutral", {}), ("Blink", {"EyeLOpen": 0, "EyeROpen": 0}),
        ("Wink L", {"EyeLOpen": 0, "EyeLSmile": 1}), ("Wink R", {"EyeROpen": 0, "EyeRSmile": 1}),
        ("Gaze -X", {"EyeBallX": -1}), ("Gaze +X", {"EyeBallX": 1}),
        ("Mouth open", {"MouthOpenY": 1}), ("Tilt", {"AngleZ": -24}),
        ("Turn", {"AngleX": 24, "AngleY": -10}), ("Half blink", {"EyeLOpen": .5, "EyeROpen": .5}),
    ]
    poses = [dict(name=name, params={"Param" + k: v for k, v in values.items()}) for name, values in samples]
    expressions = preview.preset(SimpleNamespace(poses=None, preset="expressions"), rt, params, warnings)
    for item in expressions:
        poses.append(dict(name="Expression " + item["name"], params=item["params"]))
    return poses


def interpolate(item, values, field):
    """Linearly interpolate the neighboring keyforms on each active axis."""
    choices = []
    for axis in item["axes"]:
        keys = axis["keys"]
        value = values[axis["id"]]
        j = int(np.searchsorted(keys, value))
        if j == 0 or j == len(keys) or value == keys[j]:
            choices.append([(min(j, len(keys) - 1), 1.)])
        else:
            t = (value - keys[j-1]) / (keys[j] - keys[j-1])
            choices.append([(j-1, 1-t), (j, t)])
    cells = {tuple(c["at"]): c for c in item["cells"]}
    result, opacity = 0., 0.
    for corners in itertools.product(*choices):
        weight = float(np.prod([w for _, w in corners]))
        cell = cells[tuple(i for i, _ in corners)]
        result += weight * np.asarray(cell[field], float)
        if item.get("fade"):
            opacity += weight * cell["opacity"]
    return result, opacity if item.get("fade") else item.get("alpha", 1.)


def warp_points(points, lattice):
    """Map normalized child coordinates through a regular row-major control lattice."""
    rows, cols = np.asarray(lattice.shape[:2]) - 1
    uv = points * [cols, rows]
    i, j = np.clip(np.floor(uv).astype(int), 0, [cols-1, rows-1]).T
    # Extrapolate beyond the outer keys instead of flattening the silhouette at the boundary.
    x = uv[:, :1] - i[:, None]
    y = uv[:, 1:] - j[:, None]
    return ((1-y) * ((1-x) * lattice[j, i] + x * lattice[j, i+1])
            + y * ((1-x) * lattice[j+1, i] + x * lattice[j+1, i+1]))


def software_dump(ir, poses, params, textures):
    """Approximate the authoring rig, independently of the binary MOC3."""
    nodes = ir["nodes"]
    indices = {m["id"]: i for i, m in enumerate(nodes)}
    drawables = []
    for m in nodes:
        uv = np.array(m["uv"], float).reshape(-1, 2)
        uv[:, 1] = 1 - uv[:, 1]
        drawables.append(dict(id=m["id"], texture=m["page"], uv=uv, indices=m["triangles"],
                              culling=False, blend="normal", inverted_mask=m.get("invert", False),
                              masks=[indices[k] for k in m.get("masks", [])]))
    result = dict(canvas=dict(width=ir["width"], height=ir["height"]), textures=textures,
                  drawables=drawables, poses=[])
    for pose in poses:
        values = {k: float(np.clip(pose["params"].get(k, p["default"]), p["min"], p["max"]))
                  for k, p in params.items()}
        warps = {}
        for item in ir["warps"]:
            shape, _ = interpolate(item, values, "p")
            warps[item["id"]] = (item.get("parent"), shape.reshape(item["rows"]+1, item["cols"]+1, 2))
        state = []
        for m in nodes:
            offsets, opacity = interpolate(m, values, "d")
            xy = (np.asarray(m["positions"]) + offsets).reshape(-1, 2)
            parent = m.get("parent")
            seen = set()
            while parent:
                require(parent not in seen, "Deformer cycle")
                seen.add(parent)
                parent, lattice = warps[parent]
                xy = warp_points(xy, lattice)
            state.append(dict(xy=xy, opacity=opacity, visible=opacity > 0, render_order=m["order"],
                              multiply=[1, 1, 1], screen=[0, 0, 0]))
        result["poses"].append(dict(**pose, drawables=state))
    return result


def geometry(pose, drawables, baseline):
    flips = {}
    for meta, part in zip(drawables, pose["drawables"], strict=True):
        xy = np.asarray(part["xy"]).reshape(-1, 2)
        ix = np.asarray(meta["indices"], dtype=int).reshape(-1, 3)
        require(np.isfinite(xy).all() and np.isfinite(part["opacity"]) and ix.min() >= 0
                and ix.max() < len(xy), f"Invalid geometry: {meta['id']}")
        a, b, c = xy[ix].transpose(1, 0, 2)
        u, v = b-a, c-a
        area = u[:, 0]*v[:, 1] - u[:, 1]*v[:, 0]
        reference = baseline.setdefault(meta["id"], area)
        if part["visible"] and part["opacity"] > .01:
            changed = int(np.count_nonzero((reference * area < 0) & (abs(area) > 1e-4)))
            if changed:
                flips[meta["id"]] = changed
    return flips


def render_sheet(dump, rig, output, using_core, warnings):
    eyes = [m for m in rig["nodes"] if m["id"] in ("ArtMeshOpenR", "ArtMeshOpenL")]
    require(len(eyes) == 2, "Expected both eye plates from the puppet builder")
    left, right = min(m["x"] for m in eyes), max(m["x"] + m["w"] for m in eyes)
    x, y = (left + right) / 2, sum(m["y"] + m["h"] / 2 for m in eyes) / 2
    mouth = next(m for m in rig["nodes"] if m["id"] == "ArtMeshCavity")
    r = max((right - left) * .91, 1.2 * (mouth["y"] + mouth["h"] - y))
    tile, gap, label, header = 288, 10, 32, 46
    view = raster.View.make(dump["canvas"], tile / (2*r), (x-r, y-r, x+r, y+r), supersample=2)
    rows = (len(dump["poses"]) + 3) // 4
    sheet = Image.new("RGB", (4*(tile+gap)+gap, header + rows*(tile+label+gap)), "#16202d")
    draw = ImageDraw.Draw(sheet)
    title = "Cubism Core" if using_core else "Authoring rig approximation"
    draw.text((gap, 12), "Pose review   /   " + title, fill="#e5edef", font=ImageFont.load_default(size=19))
    font = ImageFont.load_default(size=15)
    atlases = raster.Atlases(dump["textures"])
    records, baseline, neutral = [], {}, None
    for i, pose in enumerate(dump["poses"]):
        name = pose["name"]
        flips = geometry(pose, dump["drawables"], baseline)
        if flips:
            warnings.append(f"{name}: review triangles with reversed winding")
        frame = raster.downsample(raster.render(dump, pose, atlases, view, warnings), 2)
        require(np.isfinite(frame).all() and frame[:, :, 3].max() > .01, f"Empty or invalid frame: {name}")
        if neutral is None:
            neutral = frame
        changed = int(np.count_nonzero(np.max(np.abs(frame-neutral), axis=2) > 2/255))
        if i and not changed:
            warnings.append(f"{name}: no visible change from neutral in the face crop")
        visible = {m["id"]: float(s["opacity"]) if s["visible"] else 0.0
                   for m, s in zip(dump["drawables"], pose["drawables"])}
        iris = {side: visible["ArtMeshIris"+side] for side in "LR"}
        for side in "LR":
            opened = pose["params"].get(f"ParamEye{side}Open", 1)
            if opened == 0 and iris[side] > .01:
                warnings.append(f"{name}: iris {side} remains enabled at full closure")
            if opened == 1 and iris[side] < .01:
                warnings.append(f"{name}: iris {side} missing at full opening")
        if name == "Mouth open" and (not changed or visible["ArtMeshCavity"] < .01):
            warnings.append("Review mouth opening and cavity visibility")
        records.append(dict(name=name, params=pose["params"], changed_pixels=changed, flipped_triangles=flips,
                            iris_opacity=iris, mouth_opacity=visible["ArtMeshCavity"]))
        x0, y0 = gap + (i % 4)*(tile+gap), header + (i // 4)*(tile+label+gap)
        sheet.paste(raster.to_background(frame, (.85, .88, .91)), (x0, y0))
        draw.text((x0+4, y0+tile+6), f"{i+1:02}   {name}", fill="#e5edef", font=font)
    with output.open("xb") as fp:
        sheet.save(fp, "PNG")
    return records


def check(model: Path, build: Path, qa: Path, core: Path | None = None) -> dict:
    rt = Runtime(model)
    build, qa = Path(build).resolve(strict=True), Path(qa).resolve()
    require(not qa.is_relative_to(rt.root), "Keep pose checks outside the runtime")
    qa.mkdir(parents=True, exist_ok=True)
    output = qa / "poses.png"
    require(not output.exists(), "Choose a new pose sheet location")
    rig = json.loads(read_json(build / "rig.json"))
    params = {p["id"]: dict(min=p["min"], max=p["max"], default=p["def"]) for p in rig["params"]}
    curves = audit(rt, build, rig, params)
    warnings = list(rt.warnings)
    poses = pose_list(rt, params, warnings)
    if core is not None:
        with tempfile.TemporaryDirectory(dir=qa) as temp:
            dump = preview.evaluate(rt, poses, Path(temp), Path(core).resolve(strict=True))
        require(dump["moc_sha256"] == rt.files["Moc"]["sha256"], "Core loaded another model")
        same([dump["canvas"]["width"], dump["canvas"]["height"]], [rig["width"], rig["height"]], "Canvas")
        require({p["id"] for p in dump["parameters"]} == set(params), "Core parameter IDs differ")
        for p in dump["parameters"]:
            for field in ("min", "max", "default"):
                same(p[field], params[p["id"]][field], f"{p['id']} {field}")
        require({m["id"] for m in dump["drawables"]} == {m["id"] for m in rig["nodes"]},
                "Core mesh IDs differ")
        warnings.extend(dump["warnings"])
        evidence = "MOC3 evaluated with Cubism Core and rendered in software"
    else:
        textures = [rt.fs[f"Texture/{i}"] for i in range(len(rig["pages"]))]
        dump = software_dump(rig, poses, params, textures)
        evidence = "Source rig with interpolated keys, bilinear deformer approximation and exported atlases"
        warnings.append("Core was not used. MOC3 geometry and parameter ranges remain unverified.")
    records = render_sheet(dump, rig, output, core is not None, warnings)
    checksums = {f["path"]: f["sha256"] for f in rt.files.values()}
    checksums[rt.path.name] = rt.index["model_sha256"]
    return dict(evidence=evidence, core_sha256=dump.get("core_sha256"), rig_sha256=digest(build / "rig.json"),
                warnings=list(dict.fromkeys(warnings)),
                checksums=checksums, parameters=len(params), meshes=len(rig["nodes"]), motions=len(rig["motions"]),
                curves=curves, expressions=len(rt.expressions), physics=len(rig["physics"]), poses=records,
                sheet=output.name, limits="Static samples only. Check transitions, physics and tracking in the player.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("--build", required=True, type=Path)
    parser.add_argument("--qa", required=True, type=Path)
    parser.add_argument("--core", type=Path, help="Trusted local Cubism Core JS")
    args = parser.parse_args()
    try:
        report = check(**vars(args))
        with (args.qa / "validation.json").open("x", encoding="utf-8") as fp:
            json.dump(report, fp, indent=2, allow_nan=False)
        print(f"{len(report['poses'])} poses, {len(report['warnings'])} warning(s). See {args.qa}")
    except (OSError, KeyError, ValueError, TypeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Verification stopped: {exc}\n")
