"""Build a self-contained WebGL authoring preview. This does not run Cubism Core."""
from __future__ import annotations

import argparse
import base64
import json
import math
import sys
from pathlib import Path

from runtime import Runtime, read_json, require


def numbers(values, size):
    return len(values) == size and all(type(x) in (int, float) and math.isfinite(x) for x in values)


def check_rig(rig):
    """Check the dense key grids, nested deformer tree, and mesh references."""
    require(all(type(rig[k]) is int and rig[k] > 0 for k in ("width", "height")), "Bad canvas size")
    params = {p["id"] for p in rig["params"]}
    require(len(params) == len(rig["params"]), "Duplicate parameter")
    for p in rig["params"]:
        require(p["min"] <= p["def"] <= p["max"], f"Invalid range for {p['id']}")
    mesh_ids = {n["id"] for n in rig["nodes"]}
    parents = {w["id"]: w.get("parent") for w in rig.get("warps", [])}
    require(mesh_ids and len(mesh_ids) == len(rig["nodes"]), "Empty or duplicate meshes")
    require(len(parents) == len(rig.get("warps", [])), "Duplicate warp")
    for node in [*rig.get("warps", []), *rig["nodes"]]:
        name, parent = node["id"], node.get("parent")
        seen = set()
        while parent:
            require(parent in parents and parent not in seen, f"{name}: invalid warp hierarchy")
            seen.add(parent)
            parent = parents[parent]
        if "positions" in node:
            key, size = "d", len(node["positions"])
            require(size >= 6 and size % 2 == 0 and numbers(node["positions"], size)
                    and numbers(node["uv"], size), f"{name}: invalid mesh")
            indices = node["triangles"]
            require(indices and len(indices) % 3 == 0 and all(
                type(i) is int and 0 <= i < size // 2 for i in indices), f"{name}: invalid indices")
            require(0 <= node["page"] < len(rig["pages"]), f"{name}: unknown atlas")
            require(set(node.get("masks", [])) <= mesh_ids, f"{name}: unknown mask")
        else:
            require(node["rows"] > 0 and node["cols"] > 0, f"{name}: empty warp")
            key, size = "p", 2 * (node["rows"] + 1) * (node["cols"] + 1)
        counts = []
        for axis in node["axes"]:
            keys = axis["keys"]
            require(axis["id"] in params and keys and sorted(set(keys)) == keys,
                    f"{name}: invalid key axis")
            counts.append(len(keys))
        addresses = set()
        for cell in node["cells"]:
            at = tuple(cell["at"])
            require(len(at) == len(counts) and at not in addresses and all(
                type(i) is int and 0 <= i < n for i, n in zip(at, counts)), f"{name}: bad key address")
            require(numbers(cell[key], size), f"{name}: bad key geometry")
            if node.get("fade"):
                require(0 <= cell["opacity"] <= 1, f"{name}: bad opacity")
            addresses.add(at)
        require(len(addresses) == math.prod(counts), f"{name}: incomplete key grid")


def motion_data(rt, rig):
    """Read the exported parameter curves. No sounds or filesystem references are embedded."""
    ids = {p["id"] for p in rig["params"]}
    motions = []
    for group, entries in rt.spec["FileReferences"].get("Motions", {}).items():
        for i, entry in enumerate(entries):
            doc = json.loads(read_json(rt.fs[f"Motion/{group}/{i}"]))
            duration = doc["Meta"]["Duration"]
            require(0 < duration < math.inf, f"{group}: invalid duration")
            curves = []
            for curve in doc["Curves"]:
                if curve["Target"] != "Parameter" or curve["Id"] not in ids:
                    continue
                values = curve["Segments"]
                require(len(values) >= 2 and numbers(values, len(values)), f"{group}: bad curve")
                start, pos = values[0], 2
                while pos < len(values):
                    kind = values[pos]
                    pos += 7 if kind == 1 else 3
                    require(kind in (0, 1, 2, 3) and pos <= len(values) and values[pos-2] > start,
                            f"{group}: invalid curve segment")
                    start = values[pos-2]
                curves.append([curve["Id"], values])
            if curves:
                name = group if len(entries) == 1 else Path(entry["File"]).name.split(".motion3")[0]
                motions.append(dict(name=name, duration=duration, loop=doc["Meta"].get("Loop", False),
                                    curves=curves))
    return motions


def generate(build, model, out):
    """Use only the authoring geometry and the referenced runtime atlases."""
    build, out = Path(build).resolve(strict=True), Path(out).absolute()
    rt = Runtime(model)
    require(out.suffix.lower() == ".html" and not out.resolve().is_relative_to(rt.root),
            "Use a new .html file outside the runtime directory")
    source = (build / "rig.json").resolve(strict=True)
    require(source.is_relative_to(build), "Rig path escapes build directory")
    rig = json.loads(read_json(source))
    check_rig(rig)
    require(len(rig["pages"]) == len(rt.spec["FileReferences"]["Textures"]), "Atlas count changed")
    data = {key: rig[key] for key in ("name", "width", "height", "params", "nodes")}
    data["warps"] = rig.get("warps", [])
    data["art"] = []
    for i, page in enumerate(rig["pages"]):
        slot = f"Texture/{i}"
        require(rt.files[slot]["size"] == [page["w"], page["h"]], "Atlas dimensions changed")
        raw = rt.fs[slot].read_bytes()
        require(raw.startswith(b"\x89PNG\r\n\x1a\n"), "Expected PNG texture")
        data["art"].append("data:image/png;base64," + base64.b64encode(raw).decode("ascii"))
    labels = {e["id"]: e.get("label", e["id"]) for e in rig.get("expressions", [])}
    data["expressions"] = [{"id": name, "name": labels.get(name, name), "values": values}
                           for name, values in rt.expressions]
    data["motions"] = motion_data(rt, rig)
    # Escape the HTML parser's script terminator even inside application/json.
    content = json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    template = Path(__file__).with_name("gallery") / "index.html"
    html = template.read_text(encoding="utf-8").replace("__RIG_DATA__", content)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", encoding="utf-8", newline="\n") as file:
        file.write(html)
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", required=True, help="Authoring directory containing rig.json")
    parser.add_argument("--model", required=True, help="Matching exported .model3.json")
    parser.add_argument("--out", required=True, help="New offline preview .html")
    parser.add_argument("--offline", action="store_true", help="Compatibility flag, always offline")
    args = parser.parse_args()
    try:
        print(generate(args.build, args.model, args.out))
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        sys.exit(f"Gallery generation stopped: {exc}")
