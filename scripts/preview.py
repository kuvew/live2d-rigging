"""Evaluate local Cubism runtime poses, retaining parameter limits, warnings and actual applied values."""
from __future__ import annotations
import argparse
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from runtime import Runtime, read_json, require, digest


def save(path, payload):
    with path.open("x", encoding="utf-8") as fp:
        json.dump(payload, fp, ensure_ascii=False, indent=1, allow_nan=False)


def evaluate(rt, poses, directory, core):
    jobs = directory / "poses.json"
    save(jobs, poses)
    dump = directory / "dump.json"
    node = shutil.which("node")
    require(node, "Node.js not found")
    subprocess.run([node, str(HERE / "dump_pose.cjs"), str(rt.path), str(jobs), str(dump), str(core)],
                   check=True, timeout=180)
    return json.loads(read_json(dump))


def eyelids(params):
    """Three rows of static landmarks. Leave other controls at model defaults."""
    keys = [f"ParamEye{side}{suffix}" for side in "LR" for suffix in ("Open", "Smile")]
    for k in keys:
        p = params.get(k)
        require(p and p["min"] <= 0 and p["max"] >= 1 and
                p["default"] == (1 if k.endswith("Open") else 0),
                f"{k}: eyelids assumes Open 1 to 0 and Smile 0 to 1. Use --poses for this rig.")

    def pose(name, opened, smile, wink=None):
        values = {}
        for side in "LR":
            follow = wink is None or side == wink
            values[f"ParamEye{side}Open"] = opened if follow else 1
            values[f"ParamEye{side}Smile"] = smile if follow else 0
        return {"name": name, "params": values}

    items = []
    for strength, prefix in [(0, "blink"), (1, "smile")]:
        items.append(pose("open" if strength == 0 else "smile-open", 1, strength))
        for label, amount in [("50", .5), ("10", .1), ("05", .05), ("closed", 0)]:
            items.append(pose(f"{prefix}-{label}", amount, strength))
    items.extend([pose("half-lidded-35", .35, 0), pose("mix-50", .5, .5),
                  pose("mix-10", .1, .9), pose("wink-L", 0, 1, "L"), pose("wink-R", 0, 1, "R")])
    return items


def preset(args, runtime, params, warnings):
    if args.poses:
        items = json.loads(read_json(args.poses))
        require(isinstance(items, list) and items, "Expected non-empty list of poses")
        return items
    if args.preset == "rest":
        return [{"name": "rest", "params": {}}]
    if args.preset == "expressions":
        result = []
        require(runtime.expressions, "No expressions listed in the model")
        for name, entries in runtime.expressions:
            values = {}
            for p in entries:
                key, val = p["Id"], p["Value"]
                if key not in params:
                    warnings.append(f"{name}: ignored unbound expression ID {key}")
                    continue
                old = values.get(key, params[key]["default"])
                blend = p.get("Blend", "Add")
                if blend == "Add":
                    values[key] = old + val
                elif blend == "Multiply":
                    values[key] = old * val
                elif blend == "Overwrite":
                    values[key] = val
                else:
                    raise ValueError(f"{name}: unknown blend {blend}")
            result.append({"name": name, "params": values})
        return result
    if args.preset == "eyelids":
        return eyelids(params)
    if args.preset == "eyes":
        opens = [k for k in ["ParamEyeLOpen", "ParamEyeROpen"] if k in params]
        gaze = ["ParamEyeBallX", "ParamEyeBallY"]
        require(any(k in params for k in gaze), "Supply --poses with this model's actual gaze IDs")
        items = []
        for level in ([1, .5, .2, 0] if opens else [1]):
            for direction in ["center", "left", "right", "up", "down"]:
                x, y = {"center": (0,0), "left": (-1,0), "right": (1,0), "up": (0,1), "down": (0,-1)}[direction]
                if (x and gaze[0] not in params) or (y and gaze[1] not in params):
                    continue
                op = {k: params[k]["min"] + level*(params[k]["default"]-params[k]["min"]) for k in opens}
                op.update({k: params[k]["min" if z < 0 else "max"] for k,z in zip(gaze, (x,y)) if z})
                prefix = f"open{level:g}" if opens else "gaze"
                items.append({"name": f"{prefix}-{direction}", "params": op})
        return items
    keys = ("ParamAngleX", "ParamAngleY")
    require(all(k in params for k in keys), "Supply --poses with the actual head turn parameters")
    def at(k, amount):
        p = params[k]
        return p["default"] + abs(amount)*(p["min" if amount < 0 else "max"]-p["default"])
    if args.preset == "turn":
        xy = [(0,0), (-.5,0), (.5,0), (-1,0), (1,0), (0,-1), (0,1),
              (-1,-1), (-1,1), (1,-1), (1,1)]
    else:
        xy = [(math.sin(2*math.pi*i/args.frames),math.cos(2*math.pi*i/args.frames)) for i in range(args.frames)]
    return [{"name": f"{args.preset}-{i+1}", "params": {k: at(k, t) for k,t in zip(keys, values)}}
            for i, values in enumerate(xy)]


def render(dump, out, args, notes):
    import raster
    from PIL import Image, ImageDraw, ImageFont
    atlases = raster.Atlases(dump["textures"])
    crop = raster.parse_crop(args.crop)
    view = raster.View.make(dump["canvas"], args.scale, crop, args.supersample)
    require(view.height*view.width < 48000000, "Reduce --scale, --supersample or use a smaller --crop")
    font = ImageFont.load_default()
    cols = min(5, len(dump["poses"]))
    rows = (len(dump["poses"])+cols-1)//cols
    tw, th = 204, 236
    if args.preset == "eyelids":
        tw = 270
        th = min(236, max(48, round(tw * view.height / view.width)))
    sheet = Image.new("RGB", (cols*(tw+10), rows*(th+32)), "#edeaf0")
    draw = ImageDraw.Draw(sheet)
    frames = []
    for i, pose in enumerate(dump["poses"]):
        img = raster.render_pose_image(dump, pose, atlases, args.scale, crop, args.supersample, notes)
        file = f"{i+1:03d}.png"
        raster.to_transparent(img).save(out / file)
        bg = (0.12,0.11,0.16) if args.dark else (1.,1.,1.)
        tile = raster.to_background(img,bg)
        if args.preset == "sweep":
            frame = tile.copy()
            frame.thumbnail((480, 600))
            frames.append(frame)
        tile.thumbnail((tw, th))
        x, y = (i%cols)*(tw+10), (i//cols)*(th+32)
        sheet.paste(tile,(x+(tw+10-tile.width)//2,y+(th-tile.height)//2+4))
        label = pose["name"].encode("ascii", "replace").decode("ascii")
        draw.text((x+8,y+th+8), f"{i+1:03d}  " + (label[:25] if "?" not in label else ""), fill="#322842", font=font)
    sheet.save(out/"contact-sheet.png")
    if frames:
        frames[0].save(out/"sweep.gif",save_all=True,append_images=frames[1:],duration=round(1000/args.fps),loop=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("--core", default=os.environ.get("CUBISM_CORE_JS"), help="trusted local live2dcubismcore.min.js")
    parser.add_argument("--out", required=True, type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--preset", choices=["rest", "expressions", "eyes", "eyelids", "turn", "sweep"], default="rest")
    modes.add_argument("--poses", type=Path, help="JSON array of {name, params} using real model IDs")
    parser.add_argument("--dump-only", action="store_true")
    parser.add_argument("--scale", type=float, default=.35)
    parser.add_argument("--crop", help="x0,y0,x1,y1 in canvas pixels")
    parser.add_argument("--supersample", type=int, default=1)
    parser.add_argument("--frames", type=int, default=24)
    parser.add_argument("--fps", type=int, default=12)
    parser.add_argument("--dark", action="store_true", help="dark background on contact sheet and sweep")
    args = parser.parse_args()
    config = HERE.parent / "local-tools.json"
    if not args.core and config.is_file():
        local = json.loads(read_json(config))
        if local.get("core"):
            pinned = Path(local["core"])
            require(pinned.is_absolute() and pinned.is_file() and digest(pinned) == local.get("core_sha256"),
                    "Local SDK moved or changed. Check its provenance and pass --core explicitly.")
            args.core = pinned
    require(args.core, "Provide --core or CUBISM_CORE_JS for a trusted local Core SDK")
    core = Path(args.core).expanduser().resolve(strict=True)
    require(core.is_file() and core.suffix.lower()==".js", "Expected a trusted local JS SDK")
    require(2 <= args.frames <= 240 and 1 <= args.fps <= 60, "frames 2..240, fps 1..60")
    require(args.scale > 0 and 1 <= args.supersample <= 8, "Invalid scale/supersample")
    out = args.out.resolve()
    require(not out.exists(), "Choose a new --out directory")
    rt = Runtime(args.model)
    require(not out.is_relative_to(rt.root), "Place checks outside the exported runtime directory")
    warnings = list(rt.warnings)
    if args.poses or args.preset != "rest":
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out.parent) as temp:
            rest = evaluate(rt, [{"name":"rest","params":{}}], Path(temp), core)
        params = {p["id"]: p for p in rest["parameters"]}
        poses = preset(args, rt, params, warnings)
        for pose in poses:
            require(isinstance(pose.get("name"),str) and pose["name"].strip(), "Pose needs a name")
            for k,val in pose.get("params", {}).items():
                require(k in params and type(val) in (int,float) and math.isfinite(val), f"Check pose parameter {k}={val}")
        require(len({p["name"] for p in poses})==len(poses), "Duplicate pose names")
    else:
        poses = [{"name": "rest", "params": {}}]
    out.mkdir(parents=True, exist_ok=False)
    dump = evaluate(rt, poses, out, core)
    warnings.extend(dump["warnings"])
    ids = {p["id"] for p in dump["parameters"]}
    for group in rt.index["groups"]:
        if group.get("Target") == "Parameter":
            for key in group.get("Ids", []):
                if key not in ids:
                    warnings.append(f"Group {group.get('Name')} has an unbound parameter: {key}")
    if not args.dump_only:
        render(dump, out, args, warnings)
    info = {k: dump[k] for k in ["moc_sha256","core_sha256","canvas","parameters"]}
    info.update(model=rt.path.name, preset="custom" if args.poses else args.preset, drawables=len(dump["drawables"]),
                evidence="Cubism Core static evaluation, no time-based physics or player",
                scale=args.scale, crop=args.crop, supersample=args.supersample, dark=args.dark,
                warnings=list(dict.fromkeys(warnings)),
                poses=[{"file": None if args.dump_only else f"{i+1:03d}.png", "name": p["name"], "applied":p["params"]}
                       for i,p in enumerate(dump["poses"])])
    save(out/"manifest.json",info)
    print(f"{len(poses)} pose(s), {len(info['warnings'])} warning(s). See {out/'manifest.json'}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, TypeError, ValueError, KeyError, IndexError, ImportError, subprocess.SubprocessError) as exc:
        sys.exit(f"Preview stopped: {exc}")
