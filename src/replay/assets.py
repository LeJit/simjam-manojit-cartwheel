"""Load a versioned asset package, never arbitrary paths from control commands."""

import hashlib
import json
from pathlib import Path
from typing import Any


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class AssetStore:
    def __init__(self, root: Path) -> None:
        self.root = root.expanduser().resolve()
        manifest_path = self.root / "manifest.json"
        if not manifest_path.is_file() or manifest_path.stat().st_size > 1_000_000:
            raise ValueError(
                "Missing or oversized asset manifest; configure asset_root"
            )
        manifest = json.loads(manifest_path.read_text())
        if not isinstance(manifest, dict) or manifest.get("schema_version") != 1:
            raise ValueError("Unsupported asset manifest")
        hashes = manifest.get("sha256")
        if not isinstance(hashes, dict) or not 1 <= len(hashes) <= 1000:
            raise ValueError("Invalid asset checksum manifest")
        self.hashes = hashes
        for relative, expected in hashes.items():
            path = self.path(relative)
            if not path.is_file() or path.stat().st_size > 256 * 1024 * 1024:
                raise ValueError(f"Asset missing or oversized: {relative}")
            if sha256(path) != expected:
                raise ValueError(f"Asset checksum mismatch: {relative}")
        self.model_path = self.path(manifest.get("model", ""))
        if manifest.get("model") not in hashes or self.model_path.suffix != ".xml":
            raise ValueError("Model is not covered by the checksum manifest")
        self.clips: dict[str, Any] = manifest.get("clips", {})
        if not isinstance(self.clips, dict) or not self.clips:
            raise ValueError("Asset package has no clips")
        for name, clip in self.clips.items():
            if not isinstance(name, str) or not isinstance(clip, dict):
                raise ValueError("Invalid clip entry")
            path = self.path(clip.get("path", ""))
            if clip.get("path") not in hashes or path.suffix != ".npz":
                raise ValueError("Clip is not covered by the checksum manifest")

    def path(self, relative: str) -> Path:
        if not isinstance(relative, str) or not relative:
            raise ValueError("Asset path must be nonempty")
        candidate = Path(relative)
        if candidate.is_absolute() or ".." in candidate.parts:
            raise ValueError("Asset paths must be package-relative")
        path = self.root / candidate
        if path.is_symlink() or not path.resolve().is_relative_to(self.root):
            raise ValueError("Asset path escapes its package")
        return path

    def clip_path(self, name: str) -> Path:
        if name not in self.clips:
            raise ValueError(f"Unknown clip {name!r}; use list_clips")
        relative = self.clips[name]["path"]
        path = self.path(relative)
        if not path.is_file() or sha256(path) != self.hashes[relative]:
            raise ValueError(f"Clip checksum mismatch: {name}")
        return path

    def list_clips(self) -> list[dict[str, Any]]:
        return [
            {"id": name, **{k: v for k, v in clip.items() if k != "path"}}
            for name, clip in self.clips.items()
        ]
