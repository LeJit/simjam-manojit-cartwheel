"""Build locally. Does not register, upload, push, or reconfigure anything."""

import importlib.metadata
import json
import platform
import shutil
import subprocess
import sys
from pathlib import Path

import jsonschema

from .archive_tools import write_archive
from .prepare_assets import sha256

ROOT = Path(__file__).resolve().parents[1]


def validate_manifest() -> None:
    schema = json.loads((ROOT / "schemas/module.schema.json").read_text())
    meta = json.loads((ROOT / "meta.json").read_text())
    jsonschema.Draft202012Validator(schema).validate(meta)
    if meta["build"]["arch"] != ["darwin/arm64"]:
        raise ValueError("Only the validated darwin/arm64 target is enabled")


def collect_licenses(stage: Path) -> list[str]:
    members = []
    distributions = []
    for distribution in importlib.metadata.distributions():
        name = distribution.metadata["Name"] or "unknown"
        distributions.append({"name": name, "version": distribution.version})
        for relative in distribution.files or []:
            filename = relative.name.lower()
            if not filename.startswith(("license", "copying", "notice")) or Path(
                filename
            ).suffix not in ("", ".txt", ".md", ".rst"):
                continue
            original = Path(str(distribution.locate_file(relative)))
            if not original.is_file() or original.stat().st_size > 2_000_000:
                continue
            safe = "_".join(p for p in relative.parts if p not in ("..", "."))
            target = stage / "licenses" / name / safe
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(original, target)
            members.append(target.relative_to(stage).as_posix())
    path = stage / "licenses/installed-distributions.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(sorted(distributions, key=lambda x: x["name"]), indent=2) + "\n"
    )
    members.append(path.relative_to(stage).as_posix())
    for candidate in (
        Path(sys.prefix) / "LICENSE_PYTHON.txt",
        Path(sys.prefix) / "lib/python3.11/LICENSE.txt",
    ):
        if candidate.is_file():
            target = stage / "licenses/Python-LICENSE.txt"
            shutil.copyfile(candidate, target)
            members.append(target.relative_to(stage).as_posix())
            break
    # Conda packages may keep their authoritative license texts in the package
    # cache rather than Python dist-info (notably PyOpenGL and native libraries).
    for record in (Path(sys.prefix) / "conda-meta").glob("*.json"):
        data = json.loads(record.read_text())
        source = data.get("link", {}).get("source")
        name = data.get("name")
        if not isinstance(source, str) or not isinstance(name, str):
            continue
        license_root = Path(source) / "info/licenses"
        if not license_root.is_dir():
            continue
        for original in license_root.rglob("*"):
            if (
                original.is_file()
                and not original.is_symlink()
                and original.stat().st_size <= 2_000_000
            ):
                target = (
                    stage
                    / "licenses"
                    / ("conda-" + name)
                    / original.relative_to(license_root)
                )
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(original, target)
                members.append(target.relative_to(stage).as_posix())
    return sorted(set(members))


def main() -> None:
    validate_manifest()
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise RuntimeError(
            "This local build currently supports Apple Silicon macOS only"
        )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--onefile",
            "--noconfirm",
            "--clean",
            "--name",
            "main",
            "--distpath",
            str(ROOT / "dist"),
            "--workpath",
            str(ROOT / "build/pyinstaller"),
            "--specpath",
            str(ROOT / "build"),
            "--paths",
            str(ROOT / "src"),
            "--collect-all",
            "viam",
            "--collect-all",
            "mujoco",
            "--collect-all",
            "OpenGL",
            "--hidden-import",
            "mujoco.cgl",
            str(ROOT / "src/main.py"),
        ],
        check=True,
        cwd=ROOT,
    )
    stage = ROOT / "build/module-stage"
    members = ["meta.json", "dist/main", "LICENSE", "README.md", "NOTICE"]
    for name in members:
        target = stage / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)
    members.extend(collect_licenses(stage))
    archive = ROOT / "dist/archive.tar.gz"
    write_archive(stage, archive, members)
    archive.with_suffix(archive.suffix + ".sha256").write_text(sha256(archive) + "\n")
    print(
        json.dumps(
            {
                "module_archive": str(archive),
                "bytes": archive.stat().st_size,
                "platform": "darwin/arm64",
                "published": False,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
