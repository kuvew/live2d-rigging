"""Measure isolated lash height from preview.py dump.json. Never grades expressions."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys

import numpy as np

import raster
from runtime import require


def sample(dump, pose, atlases, view, selected):
    # Keep original drawable indices and all mask meshes. Preserve keyed visibility.
    layers = [d if i in selected else dict(d, visible=False)
              for i, d in enumerate(pose["drawables"])]
    alpha = raster.render(dump, dict(pose, drawables=layers), atlases, view)[..., 3]
    mass = alpha.sum(axis=0)
    valid = mass > 0.1 * view.scale
    flags = []
    if np.any(alpha[[0, -1]] > .05):
        flags.append("vertical crop clips lash")
    if not valid.all():
        flags.append("missing or faint columns")
    if flags:
        return {"y": None, "review": flags}
    # Thin decorative lashes can be disconnected too. Flag split columns for
    # visual inspection without silently removing any ink from the centroid.
    ink = alpha > .20
    split = int(np.count_nonzero((ink[1:] & ~ink[:-1]).sum(axis=0) + ink[0] > 1))
    y = view.y0 + (np.arange(view.height) + .5) / view.scale
    return {"y": round(float(np.median((y @ alpha) / mass)), 2),
            "split_columns": split, "columns": view.width,
            "alpha_width_px": round(float(np.median(mass) / view.scale), 2)}


def measure(args, data):
    by_id = {d["id"]: i for i, d in enumerate(data["drawables"])}
    require(args.reference in {p["name"] for p in data["poses"]}, "Unknown reference pose")
    eyes, observed = {}, list(args.watch)
    for spec in args.eye:
        require(len(spec) >= 3, "--eye needs LABEL x0,y0,x1,y1 and lash drawable IDs")
        label, rect, *ids = spec
        require(label not in eyes, f"Duplicate eye label {label}")
        box = tuple(map(float, rect.split(",")))
        require(len(box) == 4 and all(map(math.isfinite, box)), f"Bad crop for {label}")
        view = raster.View.make(data["canvas"], 2, box)
        require(2 <= view.width <= 1024 and view.width * view.height <= 2000000,
                f"Use a narrow vertical strip through {label}")
        for k in ids:
            require(k in by_id, f"Unknown drawable {k}")
            require(data["drawables"][by_id[k]]["blend"] == "normal",
                    f"{k}: use visual review for non-normal blend")
        eyes[label] = (view, {by_id[k] for k in ids})
        observed.extend(ids)
    for k in observed:
        require(k in by_id, f"Unknown drawable {k}")
    result = {"moc_sha256": data["moc_sha256"], "core_sha256": data["core_sha256"],
              "reference": args.reference, "eyes": args.eye,
              "units": "canvas px, positive down. Isolated lash alpha only. Inspect composites.",
              "warnings": data["warnings"], "poses": {}}
    atlases = raster.Atlases(data["textures"])
    for pose in data["poses"]:
        states = {k: {f: pose["drawables"][by_id[k]][f] for f in ("opacity", "visible")}
                  for k in observed}
        result["poses"][pose["name"]] = {
            "layers": states, "params": pose["params"],
            "eyes": {label: sample(data, pose, atlases, view, ids)
                     for label, (view, ids) in eyes.items()}}
    baseline = result["poses"][args.reference]["eyes"]
    for row in result["poses"].values():
        for label, m in row["eyes"].items():
            start = baseline[label]["y"]
            m["dy"] = None if start is None or m["y"] is None else round(m["y"] - start, 2)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dump", type=Path, help="local preview.py dump.json with the original atlases")
    parser.add_argument("--eye", action="append", nargs="+", required=True, metavar="VALUE",
                        help="LABEL x0,y0,x1,y1 UPPER_ID [CLOSED_ID SMILE_ID ...], one strip per eye")
    parser.add_argument("--watch", action="append", default=[], help="also log opacity and visibility of this ID")
    parser.add_argument("--reference", default="open", help="name of the open-eye pose")
    parser.add_argument("--out", type=Path, help="new JSON outside the model folder, otherwise print to stdout")
    args = parser.parse_args()
    data = raster.load_dump(args.dump)
    if args.out:
        out = args.out.resolve()
        require(not out.is_relative_to(Path(data["model3"]).resolve().parent),
                "Write outside the runtime directory")
        require(not out.exists(), "Choose a new --out file")
    record = measure(args, data)
    if args.out:
        with out.open("x", encoding="utf-8") as fp:
            json.dump(record, fp, indent=2, ensure_ascii=False, allow_nan=False)
        missing = sum(m["dy"] is None for p in record["poses"].values() for m in p["eyes"].values())
        split = sum(bool(m.get("split_columns")) for p in record["poses"].values() for m in p["eyes"].values())
        print(f"{len(record['poses'])} poses, {missing} unmeasured eye samples, {split} with split columns. "
              "Inspect composites and warnings.")
    else:
        print(json.dumps(record, indent=2, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        sys.exit(f"Lash measurement stopped: {exc}")
