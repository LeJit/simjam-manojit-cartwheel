import json
import tarfile
from io import BytesIO
from pathlib import Path

import numpy as np

from .build_module import validate_manifest
from .prepare_assets import sha256

ROOT = Path(__file__).resolve().parents[1]


def check_assets(path: Path) -> None:
    with tarfile.open(path) as archive:
        entries = archive.getmembers()
        names = {item.name for item in entries}
        if any(
            not item.isfile()
            or item.name.startswith("/")
            or ".." in Path(item.name).parts
            for item in entries
        ):
            raise ValueError("Asset archive contains unsafe entries")
        stream = archive.extractfile("manifest.json")
        if stream is None:
            raise ValueError("Missing asset manifest")
        manifest = json.load(stream)
        if names != {*manifest["sha256"], "manifest.json"}:
            raise ValueError("Asset archive contains unlisted files")
        for name, expected in manifest["sha256"].items():
            stream = archive.extractfile(name)
            if stream is None:
                raise ValueError("Asset archive member is missing")
            import hashlib

            if hashlib.sha256(stream.read()).hexdigest() != expected:
                raise ValueError("Asset archive checksum mismatch")
        for descriptor in manifest["clips"].values():
            stream = archive.extractfile(descriptor["path"])
            if stream is None:
                raise ValueError("Clip archive member is missing")
            with np.load(BytesIO(stream.read()), allow_pickle=False) as clip:
                if set(clip.files) != {"qpos", "qvel", "timestamps", "metadata"}:
                    raise ValueError("Clip contains private/non-runtime arrays")
                meta = json.loads(str(clip["metadata"]))
                if set(meta) != {
                    "schema_version",
                    "clip_label",
                    "fps",
                    "model_sha256",
                    "landmark_rmse_m",
                }:
                    raise ValueError("Clip contains non-runtime source metadata")
        if set(manifest["clips"]) != {"original", "failed-front-flip"}:
            raise ValueError("Both approved clips must be included")


def main() -> None:
    validate_manifest()
    path = ROOT / "dist/archive.tar.gz"
    with tarfile.open(path) as archive:
        names = archive.getnames()
        allowed = {"meta.json", "dist/main", "LICENSE", "README.md", "NOTICE"}
        if any(
            name not in allowed and not name.startswith("licenses/") for name in names
        ):
            raise ValueError("Module archive contains unexpected files")
        if (
            not allowed.issubset(names)
            or not archive.getmember("dist/main").mode & 0o111
        ):
            raise ValueError(
                "Module archive is incomplete or entrypoint is not executable"
            )
        for item in archive.getmembers():
            if (
                not item.isfile()
                or item.name.startswith("/")
                or ".." in Path(item.name).parts
            ):
                raise ValueError("Unsafe module archive member")
    check_assets(ROOT / "dist/simjam-assets-0.0.1.tar.gz")
    print(
        json.dumps(
            {
                "module_sha256": sha256(path),
                "package_checks": "passed",
                "registry_release": "not performed",
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
