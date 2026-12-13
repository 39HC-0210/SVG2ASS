"""Stage the standard public distribution. Never collect local images or profiles."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from svg2ass import VERSION

APP = "SVG2ASS"
NAME = f"{APP}-{VERSION}-win64"
SKIP = {"__pycache__", ".pytest_cache", ".git", ".ruff_cache"}


def source_files():
    # Use the same explicit file list as the repository, including in a source ZIP checkout.
    for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines():
        if line.startswith("!/") and not line.endswith("/"):
            path = ROOT / line[2:]
            resolved = path.resolve(strict=True)
            if resolved != path or not resolved.is_relative_to(ROOT) or not resolved.is_file():
                raise ValueError(f"Unexpected source path: {path}")
            yield path


def files(item: Path):
    paths = sorted(item.rglob("*")) if item.is_dir() else [item]
    for file in paths:
        if (
            file.is_file()
            and not (set(file.parts) & SKIP)
            and file.suffix not in (".pyc", ".pyo", ".log", ".part")
        ):
            yield file


def digest(path):
    with path.open("rb") as f:
        result = sha256()
        for block in iter(lambda: f.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def zip_items(dest, paths, base, root, compression=ZIP_DEFLATED):
    with ZipFile(dest, "w", compression=compression) as z:
        for item in paths:
            z.write(item, (Path(root) / item.relative_to(base)).as_posix())
    with ZipFile(dest) as z:
        bad = z.testzip()
        if bad:
            raise ValueError(f"Archive check failed for {bad}")


def install_package(makensis, stage, out):
    tracked = tuple(files(stage))
    directories = sorted(
        {d for f in tracked for d in f.relative_to(stage).parents if d.parts},
        key=lambda d: len(d.parts),
        reverse=True,
    )
    rows = ['  Delete "$INSTDIR\\' + str(f.relative_to(stage)).replace("$", "$$") + '"' for f in tracked]
    rows.extend('  RMDir "$INSTDIR\\' + str(d).replace("$", "$$") + '"' for d in directories)
    manifest = ROOT / "build" / "uninstall.nsh"
    manifest.write_text("\n".join(rows) + "\n", "utf-8-sig")
    size = sum(f.stat().st_size for f in tracked)
    args = [
        str(makensis),
        "/V3",
        "/INPUTCHARSET",
        "UTF8",
        "/DVERSION=" + VERSION,
        "/DSOURCE=" + str(stage),
        "/DDEST=" + str(out),
        "/DDELETE_LIST=" + str(manifest),
        "/DSIZE_KB=" + str((size + 1023) // 1024),
        str(ROOT / "tools" / "setup.nsi"),
    ]
    subprocess.run(args, check=True, cwd=ROOT / "tools")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--nsis", type=Path, help="Path to makensis.exe (3.13)")
    p.add_argument(
        "--qt-sources", type=Path, help="Folder with matching .tar.xz archives and verified .sha256 files"
    )
    p.add_argument(
        "--licenses", type=Path, default=ROOT / "licenses", help="External third-party license directory"
    )
    p.add_argument("--output", type=Path, default=ROOT / "release")
    p.add_argument(
        "--runtime-only", action="store_true", help="Stage the runtime without creating ZIP archives"
    )
    args = p.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    stage = out / APP
    if stage.exists():
        raise FileExistsError(f"Choose an empty staging directory. Already exists: {stage}")
    if not args.licenses.is_dir() and (args.nsis or not args.runtime_only):
        raise FileNotFoundError("Supply third-party notices via --licenses to create release packages.")
    shutil.copytree(ROOT / "build" / "dist" / APP, stage)
    if args.licenses.is_dir():
        shutil.copytree(args.licenses, stage / "licenses", ignore=shutil.ignore_patterns(*SKIP))
    packages = []
    if args.nsis:
        setup = out / (NAME + "-Setup.exe")
        install_package(args.nsis.resolve(), stage, setup)
        packages.append(setup)
    if not args.runtime_only:
        portable = out / (NAME + "-Portable.zip")
        zip_items(portable, files(stage), stage, APP)
        packages.append(portable)
        source = out / (f"{APP}-{VERSION}-Source.zip")
        contents = list(source_files())
        zip_items(source, contents, ROOT, APP)
        packages.append(source)
        if args.qt_sources:
            qt = args.qt_sources.resolve()
            parts = sorted(qt.glob("*.tar.xz"))
            if len(parts) < 5:
                raise ValueError("Missing Qt source archives")
            for archive in parts:
                sha = Path(str(archive) + ".sha256").read_text("utf-8-sig").strip().split()[0].lower()
                if digest(archive) != sha:
                    raise ValueError(f"Hash mismatch: {archive.name}")
            companion = out / ("Qt-6.10.2-Sources.zip")
            zip_items(companion, files(qt), qt, "Qt-6.10.2-Sources", ZIP_STORED)
            packages.append(companion)
    manifest = "".join(f"{digest(item)}  {item.name}\n" for item in packages)
    (out / "SHA256SUMS.txt").write_text(manifest, "utf-8")
    print(manifest)


if __name__ == "__main__":
    main()
