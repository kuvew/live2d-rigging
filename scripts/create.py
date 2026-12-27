"""Turn a flat illustration and Codex's image-specific landmarks into an editable local model."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

from runtime import Runtime, digest, require, read_json

HERE = Path(__file__).resolve().parent


def run_export(args, *options):
    cmd = [sys.executable, "-E", "-s", "-X", "utf8", "-B", str(HERE/"exporter"/"export.py"),
           "--cache", str(args.cache.expanduser().resolve()/"exporter"), *map(str, options)]
    if args.offline:
        cmd.append("--offline")
    subprocess.run(cmd, check=True)


def bundle(rt, dest):
    # Exclude authoring files, landmarks, local tooling, diagnostics and unreferenced files.
    entries = {rt.path.name:rt.path}
    for key, file in rt.files.items():
        entries[file["path"]] = rt.fs[key]
    with zipfile.ZipFile(dest, "x", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
        for name, path in entries.items():
            z.write(path, name)
    with zipfile.ZipFile(dest) as z:
        require(z.testzip() is None and set(z.namelist()) == entries.keys(), "Package verification failed")
        for name, path in entries.items():
            require(z.read(name) == path.read_bytes(), f"Package mismatch: {name}")


def create(args):
    from gallery import check_rig, generate
    from puppet import build_scene
    from verify_model import check
    image, plan_file = (f.expanduser().resolve(strict=True) for f in (args.image, args.plan))
    out = args.out.expanduser().absolute()
    require(not os.path.lexists(out), "Use a fresh --out folder. Previous versions are never overwritten.")
    require(plan_file.stat().st_size < 256_000, "Expected a small JSON landmark file.")
    plan = json.loads(read_json(plan_file))
    require(isinstance(plan,dict), "Expected a JSON object.")
    core = None
    if args.core and shutil.which("node"):
        core = Path(args.core).expanduser().resolve(strict=True)
        require(core.is_file() and core.suffix.lower()==".js", "Expected a trusted Core JS file")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".rig-", dir=out.parent) as stage:
        root = Path(stage)/"model"
        root.mkdir()
        source, qa, build = root/"Source", root/"QA", root/"Build"
        ir, stats = build_scene(image, plan, build, source, qa)
        check_rig(ir)
        name = ir["name"]
        (source/"landmarks.json").write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Prepared {len(ir['nodes'])} layers and {len(ir['params'])} controls.", flush=True)
        notices = build/"export-notices.json"
        run_export(args, "--build", build, "--out", root, "--notices", notices)
        model = root/"Runtime"/f"{name}.model3.json"
        report = check(model, build, qa, core=core)
        report["export_notices"] = json.loads(read_json(notices))
        for target, items in report["export_notices"].items():
            report["warnings"].extend(f"PSD2Live {target}: {item}" for item in items)
        if args.core and not core:
            report["warnings"].append("Node.js not found. Only authoring poses were checked.")
        report.update(source_sha256=digest(image), rig=stats, model=name,
                      editor_open_verified=False, playback_verified=False,
                      exporter="PSD2Live 4.1.3", eye_closure="separate",
                      review_required=["neutral", "gaze", "expressions", "mouth", "hair", "tilt", "physics"])
        generate(build, model, root/"Preview.html")
        bundle(Runtime(model), root/f"{name}-Runtime.zip")
        (qa/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
        require(not os.path.lexists(out), "Destination appeared while building. Choose another output path.")
        root.rename(out)
    print(f"Created {out}\nOpen Source/{name}.cmo3 in Cubism Editor. Inspect QA/poses.png and Preview.html.")
    print(f"Evidence: {report['evidence']}. Editor and live playback require separate review.")
    print("Eyes stay open. Blinking and closed-eye expressions require separate rigging.")
    for warning in report["warnings"]:
        print("Review:",warning)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", type=Path)
    parser.add_argument("--plan", type=Path, help="Landmark JSON authored by Codex for this specific image")
    parser.add_argument("--out", type=Path, help="New project folder")
    parser.add_argument("--cache", type=Path, default=Path(os.getenv("LOCALAPPDATA", Path.home()/".cache"))/"live2d-rigging"/"v3")
    parser.add_argument("--offline", action="store_true", help="Only use verified tools already in the cache")
    parser.add_argument("--prepare", action="store_true", help="Verify the image libraries and prepare the exporter")
    parser.add_argument("--core", default=os.getenv("CUBISM_CORE_JS"), help="Optional trusted local Cubism Core JS")
    args = parser.parse_args()
    if args.prepare:
        if args.image or args.plan or args.out:
            parser.error("--prepare is a separate preflight")
        import puppet
        import gallery
        import verify_model
        run_export(args, "--prepare")
    elif not (args.image and args.plan and args.out):
        parser.error("supply --image, --plan and --out")
    else:
        create(args)


if __name__ == "__main__":
    try:
        main()
    except (ImportError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        sys.exit(f"Creation stopped: {error}")
