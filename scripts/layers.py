"""Read-only PSD layer inventory and comparison. Python 3.10+, psd-tools, Pillow."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys


def inspect_psd(path: Path) -> dict:
    from psd_tools import PSDImage

    if not path.is_file():
        raise ValueError("expected a readable PSD file")
    with path.open("rb") as source:
        psd = PSDImage.open(source)
    canvas = {"size": psd.size, "mode": psd.color_mode.name, "depth": psd.depth}
    rgb8 = canvas["mode"] == "RGB" and psd.depth == 8
    rows = []

    def walk(parent, ancestors):
        for index, layer in enumerate(parent):
            group = layer.is_group()
            x0, y0, x1, y1 = layer.bbox
            row = {
                "name": layer.name, "parents": ancestors, "index": index,
                "kind": layer.kind, "group": group, "bbox": layer.bbox,
                "opacity": layer.opacity, "visible": layer.visible,
                "effective_visible": layer.is_visible(), "blend": layer.blend_mode.name,
                "mask": layer.has_mask(), "vector_mask": layer.has_vector_mask(),
                "clipping": layer.clipping, "rgba_sha256": None,
            }
            flags = []
            if not layer.name.strip():
                flags.append("blank_name")
            if group:
                if not len(layer):
                    flags.append("empty_group")
            else:
                if x0 < 0 or y0 < 0 or x1 > psd.width or y1 > psd.height:
                    flags.append("out_of_bounds")
                if layer.kind != "pixel":
                    flags.append("non_pixel")
                elif x0 >= x1 or y0 >= y1 or not layer.has_pixels():
                    flags.append("empty")
                elif rgb8:
                    image = layer.topil(apply_icc=False)
                    if image is None:
                        flags.append("pixels_unavailable")
                    else:
                        rgba = image.convert("RGBA")
                        if rgba.getchannel("A").getbbox() is None:
                            flags.append("empty")
                        row["rgba_sha256"] = sha256(rgba.tobytes()).hexdigest()
                        del image, rgba
            row["flags"] = flags
            rows.append(row)
            if group:
                walk(layer, ancestors + [layer.name])

    walk(psd, [])
    # A PSD folder and the pixel layer inside it often intentionally share a name.
    for row in rows:
        row["key"] = ("group:" if row["group"] else "layer:") + row["name"]
    counts = Counter(r["key"] for r in rows)
    for row in rows:
        if counts[row["key"]] > 1:
            row["flags"].append("duplicate_name")
    return {
        "path": str(path), "canvas": canvas, "rgb8": rgb8,
        "groups": sum(r["group"] for r in rows),
        "layers": sum(not r["group"] for r in rows),
        "duplicate_names": sorted(n for n, count in counts.items() if count > 1),
        "flags": dict(Counter(f for r in rows for f in r["flags"])),
        "items": rows,
    }


def compare(before: dict, after: dict) -> dict:
    skip = set(before["duplicate_names"]) | set(after["duplicate_names"])
    old, new = ({r["key"]: r for r in doc["items"] if r["key"] not in skip}
                for doc in (before, after))
    changed, unverified = {}, []
    for name in sorted(old.keys() & new.keys()):
        a, b = old[name], new[name]
        fields = [k for k in a if k not in ("flags", "rgba_sha256") and a[k] != b[k]]
        if not (a["group"] and b["group"]):
            if not (a["rgba_sha256"] and b["rgba_sha256"]):
                unverified.append(name)
            elif a["rgba_sha256"] != b["rgba_sha256"]:
                fields.append("rgba_sha256")
        if fields:
            changed[name] = fields
    return {
        "canvas_changed": before["canvas"] != after["canvas"],
        "added": sorted(new.keys() - old.keys()), "removed": sorted(old.keys() - new.keys()),
        "changed": changed, "skipped_duplicates": sorted(skip),
        "rgba_unverified": unverified,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("revision", type=Path, nargs="?")
    args = parser.parse_args()
    docs = []
    for path in (args.original, args.revision):
        if path is None:
            continue
        try:
            docs.append(inspect_psd(path))
        except ImportError as exc:
            print(json.dumps({"error": f"Requires psd-tools and Pillow: {exc}"}))
            return 2
        except Exception as exc:
            print(json.dumps({"path": str(path), "error": f"{type(exc).__name__}: {exc}"}))
            return 2
    result = {"documents": docs}
    if len(docs) == 2:
        result["diff"] = compare(*docs)
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
