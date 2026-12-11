"""Copy an explicit public-safe subset from the development project."""

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import numpy as np

from .archive_tools import write_archive

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.0.1"
CLIPS = {
    "original": ("data/g1_motion.npz", "Original choreography"),
    "failed-front-flip": (
        "data/clips/failed-front-flip/g1_motion.npz",
        "Captured failed front flip",
    ),
}


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def sanitize_trajectory(
    source: Path, target: Path, model_hash: str, label: str
) -> dict[str, Any]:
    with np.load(source, allow_pickle=False) as clip:
        qpos, qvel, times = (
            np.array(clip[key], dtype=np.float64)
            for key in ("qpos", "qvel", "timestamps")
        )
        raw = json.loads(str(clip["metadata"]))
    if raw.get("model_sha256") != model_hash:
        raise ValueError("Trajectory does not match the approved G1 model")
    if qpos.ndim != 2 or qpos.shape[1] != 36 or qvel.shape != (len(qpos), 35):
        raise ValueError("Expected a 29-joint floating-base G1 trajectory")
    if (
        len(qpos) < 2
        or times.shape != (len(qpos),)
        or times[0] != 0
        or np.any(np.diff(times) <= 0)
    ):
        raise ValueError("Invalid trajectory cadence")
    if not all(np.isfinite(value).all() for value in (qpos, qvel, times)):
        raise ValueError("Trajectory contains non-finite values")
    fps = float(raw["fps"])
    error = float(raw["landmark_rmse_m"])
    if not np.isfinite(fps) or fps <= 0 or not np.isfinite(error) or error < 0:
        raise ValueError("Invalid public motion metrics")
    # Deliberately omit source_points, source_bones, video/source hashes,
    # actor identities, job IDs, source filenames and capture manifests.
    metadata = {
        "schema_version": 1,
        "clip_label": label,
        "fps": fps,
        "model_sha256": model_hash,
        "landmark_rmse_m": error,
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        target,
        qpos=qpos,
        qvel=qvel,
        timestamps=times,
        metadata=json.dumps(metadata, sort_keys=True),
    )
    return {
        "path": str(target.name),
        "label": label,
        "frames": len(qpos),
        "duration_seconds": float(times[-1]),
        "fps": fps,
        "landmark_rmse_m": error,
    }


def prepare(source: Path, output: Path, archive: Path) -> dict[str, Any]:
    source, output = source.resolve(), output.resolve()
    if output == source or output.is_relative_to(source):
        raise ValueError("Use a separate submission staging directory")
    lock = json.loads((source / "assets/g1.lock.json").read_text())
    hashes: dict[str, str] = {}
    for name, expected in lock["sha256"].items():
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Unsafe path in model lock")
        original = source / "models/unitree_g1" / relative
        if original.is_symlink() or sha256(original) != expected:
            raise ValueError(f"Model does not match upstream lock: {name}")
        target = output / "g1" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original, target)
        hashes[target.relative_to(output).as_posix()] = expected
    model_hash = hashes["g1/g1.xml"]
    descriptors = {}
    for name, (relative, label) in CLIPS.items():
        target = output / "clips" / f"{name}.npz"
        descriptor = sanitize_trajectory(source / relative, target, model_hash, label)
        descriptor["path"] = target.relative_to(output).as_posix()
        descriptors[name] = descriptor
        hashes[descriptor["path"]] = sha256(target)
    notice = output / "ASSET_NOTICE.txt"
    notice.write_text(
        "Unitree G1: BSD-3-Clause; full notice in g1/LICENSE.\n"
        f"Model source: {lock['repository']} at {lock['revision']}.\n"
        "Prepared G1 motion trajectories shared with the owner's authorization.\n"
        "Motion authored/captured through Cartwheel. No raw video, FBX, Blender "
        "scene, human skeleton arrays, API credentials or capture job records included.\n"
        "Kinematic reference replay; physical execution has NOT been validated.\n"
    )
    hashes["ASSET_NOTICE.txt"] = sha256(notice)
    manifest = {
        "schema_version": 1,
        "version": VERSION,
        "model": "g1/g1.xml",
        "clips": descriptors,
        "sha256": hashes,
        "model_upstream": {
            "repository": lock["repository"],
            "revision": lock["revision"],
        },
    }
    (output / "manifest.json").write_text(
        json.dumps(manifest, sort_keys=True, indent=2) + "\n"
    )
    write_archive(output, archive, [*hashes, "manifest.json"])
    archive.with_suffix(archive.suffix + ".sha256").write_text(sha256(archive) + "\n")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-project", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=ROOT / ".local/assets")
    parser.add_argument(
        "--archive", type=Path, default=ROOT / f"dist/simjam-assets-{VERSION}.tar.gz"
    )
    args = parser.parse_args()
    manifest = prepare(args.source_project, args.output_dir, args.archive)
    print(
        json.dumps(
            {
                "clips": manifest["clips"],
                "archive": str(args.archive),
                "asset_files": len(manifest["sha256"]),
                "uploaded": False,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
