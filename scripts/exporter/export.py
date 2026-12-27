"""Compile the local scene adapter, export a rig, and check it before delivery.

Only tools in sources.json are downloaded. No artwork or scene data is sent.
--prepare verifies a fresh installation without a model. --offline forbids downloads.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import ntpath
import os
from pathlib import Path, PureWindowsPath
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from runtime import Runtime, digest, require

DEFAULT_CACHE = Path.home() / ".cache" / "live2d-rigging" / "exporter"


def acquire(item, cache, offline):
    """Use only verified regular files, never replace a user's existing cache entry."""
    path = cache / item["name"]
    if not path.exists():
        require(not offline, f"Missing {path}. Run --prepare online or supply the pinned file.")
        print(f"Downloading {item['name']} ({item['size'] / 1e6:.1f} MB)", flush=True)
        cache.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            part = Path(tmp) / item["name"]
            h = hashlib.sha256()
            with urllib.request.urlopen(item["url"], timeout=90) as response, part.open("xb") as output:
                require(response.geturl().startswith("https://"), "Expected an HTTPS download")
                while data := response.read(1024 * 1024):
                    require(output.tell() + len(data) <= item["size"], f"Oversized download: {path.name}")
                    h.update(data)
                    output.write(data)
            require(h.hexdigest() == item["sha256"], f"Download checksum mismatch: {path.name}")
            if not path.exists():
                part.rename(path)
    require(not path.is_symlink() and path.is_file() and path.stat().st_size == item["size"]
            and digest(path) == item["sha256"], f"Unverified file: {path}. Choose a clean --cache.")
    return path


def tools(args, scratch):
    sources = {t["name"]: t for t in json.loads((HERE / "sources.json").read_text("utf-8"))}
    cache = args.cache.expanduser().resolve()

    def get(name):
        return acquire(sources[name], cache, args.offline)

    # The pinned PSD2Live release uses Java class version 69. A user-supplied
    # JDK is explicit on Windows so a system Java 17 cannot silently take over.
    jdk = args.jdk_home
    if jdk is None and sys.platform == "win32" and platform.machine().lower() in ("amd64", "x86_64"):
        with zipfile.ZipFile(get("temurin25.zip")) as archive:
            archive.extractall(scratch)
        jdk = scratch / "jdk-25.0.5.1+2"
    if jdk is None and os.environ.get("JAVA_HOME"):
        jdk = Path(os.environ["JAVA_HOME"])
    require(jdk is not None, "Supply a trusted local JDK 25 with --jdk-home or JAVA_HOME on this platform.")
    java = jdk.expanduser().resolve() / "bin" / ("java.exe" if os.name == "nt" else "java")
    require(java.is_file(), f"No JDK executable at {java}")
    env = os.environ.copy()
    for key in ("JDK_JAVA_OPTIONS", "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "CLASSPATH"):
        env.pop(key, None)
    env.update(JAVA_HOME=str(java.parent.parent), TEMP=str(scratch), TMP=str(scratch))

    def run(*argv):
        cmd = [str(java), "-Xmx3g", "-Djava.awt.headless=true", f"-Duser.home={scratch}",
               f"-Djava.io.tmpdir={scratch}", *map(str, argv)]
        result = subprocess.run(cmd, cwd=scratch, env=env, timeout=600, capture_output=True,
                                encoding="utf-8", errors="replace")
        if result.returncode:
            raise ValueError(f"Java exited with {result.returncode}:\n{(result.stdout + result.stderr)[:4000]}")
        return result.stdout + result.stderr

    require(re.search(r'version "25(?:[."]|$)', run("-version")), "Expected JDK 25")
    library = get("PSD2Live-4.1.3-headless.jar")
    compiler = get("compiler.jar")
    classes = scratch / "classes"
    require(all(os.pathsep not in str(p) for p in (library, compiler, classes)),
            "Java classpath separator in a tool path. Choose a different cache or temporary directory.")
    # The verified headless JAR supplies its own Kotlin 2.4 metadata and stdlib.
    # The pinned standalone compiler is 2.2.20. Compile only this adapter.
    print("Compiling the PSD2Live adapter", flush=True)
    run("-cp", os.pathsep.join(map(str, (compiler, library))), "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler",
        "-no-stdlib", "-no-reflect", "-Xskip-metadata-version-check", "-jvm-target", "17",
        "-classpath", library, "-d", classes, HERE / "Export.kt")
    require((classes / "ExportKt.class").is_file(), "Adapter compilation failed")

    def convert(build, stage):
        print(run("-cp", os.pathsep.join(map(str, (classes, library))), "ExportKt", build, stage), end="")

    return convert


def filename(name):
    require(isinstance(name, str) and name.strip() and name == name.strip()
            and not name.endswith(".") and not re.search(r'[<>:"/\\|?*\x00-\x1f]', name),
            f"Invalid local filename: {name!r}")
    reserved = ntpath.isreserved(name) if hasattr(ntpath, "isreserved") else PureWindowsPath(name).is_reserved()
    require(not reserved, f"Reserved local filename: {name!r}")
    return name


def preflight(build, out):
    from PIL import Image

    def local(relative):
        file = build / relative
        require(file.is_file() and file.resolve().is_relative_to(build), f"Missing or external input: {relative}")
        return file

    rig = json.loads(local("rig.json").read_text(encoding="utf-8"))
    name = filename(rig["name"])
    source = out / "Source"
    psd = source / f"{name}.psd"
    require(source.resolve() == source and psd.is_file() and not psd.is_symlink(),
            f"Expected the layered source at {psd}")
    for dest in (out / "Runtime", source / f"{name}.cmo3", source / f"{name}.can3"):
        require(not os.path.lexists(dest), f"Output exists. Choose a fresh output directory: {dest}")
    with Image.open(psd, formats=["PSD"]) as image:
        require(image.size == (rig["width"], rig["height"]), "PSD and rig canvas sizes differ")
    require(rig["nodes"] and rig["pages"], "A scene needs meshes and atlas pages")
    for group in ("nodes", "expressions", "motions"):
        ids = [filename(row["id"]).casefold() for row in rig.get(group, [])]
        require(len(set(ids)) == len(ids), f"Duplicate filenames in {group}")
    for page in rig["pages"]:
        with Image.open(local(filename(page["file"])), formats=["PNG"]) as image:
            require(image.size == (page["w"], page["h"]), "Atlas and rig page sizes differ")
    for mesh in rig["nodes"]:
        tile = local(f"tiles/{mesh['id']}.rgba")
        require(tile.stat().st_size == mesh["w"] * mesh["h"] * 4, f"Invalid tile: {tile.name}")
    return rig


def verify(stage, build, rig):
    name = rig["name"]
    runtime = Runtime(stage / "Runtime" / f"{name}.model3.json")
    refs = runtime.spec["FileReferences"]
    require(len(refs["Textures"]) == len(rig["pages"]), "Atlas count mismatch")
    for index, page in enumerate(rig["pages"]):
        require(runtime.files[f"Texture/{index}"]["sha256"] == digest(build / page["file"]),
                f"Exported atlas {index} differs from the build")
    require(len(runtime.expressions) == len(rig.get("expressions", [])), "Expression count mismatch")
    motions = sum(map(len, refs.get("Motions", {}).values()))
    require(motions == len(rig.get("motions", [])), "Motion count mismatch")
    if rig.get("physics"):
        physics = json.loads(runtime.fs["Physics"].read_text(encoding="utf-8"))
        require(len(physics["PhysicsSettings"]) == len(rig["physics"]), "Physics count mismatch")
    files = [stage / "Source" / f"{name}.cmo3"]
    animation = stage / "Source" / f"{name}.can3"
    if motions or animation.exists():
        files.append(animation)
    for file in files:
        require(file.is_file() and file.stat().st_size > 0, f"Missing {file.name}")
    for warning in runtime.warnings:
        print("Runtime warning:", warning)
    print(f"Checked {len(runtime.files)} references, {len(runtime.expressions)} expressions, {motions} motions")
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, help="Directory containing rig.json, PNG atlases and tiles/*.rgba")
    parser.add_argument("--out", type=Path, help="Project directory with Source/<name>.psd and no prior export")
    parser.add_argument("--notices", type=Path, help="Save PSD2Live notices in a new JSON file")
    parser.add_argument("--cache", type=Path, default=os.environ.get("LIVE2D_EXPORT_CACHE", DEFAULT_CACHE),
                        help="Verified tool archives. Defaults to ~/.cache/live2d-rigging/exporter")
    parser.add_argument("--offline", action="store_true", help="Use only locally available pinned archives")
    parser.add_argument("--prepare", action="store_true", help="Verify tools and compile a test adapter, then stop")
    parser.add_argument("--jdk-home", type=Path, help="Use a trusted installed JDK 25 instead of portable Temurin")
    args = parser.parse_args()
    if not args.prepare:
        if not (args.build and args.out):
            parser.error("Supply --build and --out or use --prepare")
        build, out = (p.expanduser().resolve(strict=True) for p in (args.build, args.out))
        rig = preflight(build, out)
    with tempfile.TemporaryDirectory(prefix="live2d-export-") as tmp:
        convert = tools(args, Path(tmp))
        if args.prepare:
            print("Export tools verified")
            return
        # Only place the new files in the project after CMO3 readback and runtime checks.
        with tempfile.TemporaryDirectory(prefix=".export-", dir=out) as temp:
            stage = Path(temp)
            convert(build, stage)
            files = verify(stage, build, rig)
            if args.notices:
                with args.notices.open("xb") as output:
                    output.write((stage / "export-notices.json").read_bytes())
            for file in files:
                with file.open("rb") as src, (out / "Source" / file.name).open("xb") as dst:
                    shutil.copyfileobj(src, dst)
            (stage / "Runtime").rename(out / "Runtime")
        print("Export checked. Open the project in Cubism Editor and test playback before release.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, ImportError, TypeError, KeyError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        sys.exit(f"Export failed: {exc}")
