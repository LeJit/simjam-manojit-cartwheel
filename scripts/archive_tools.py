import gzip
import tarfile
from pathlib import Path


def write_archive(root: Path, output: Path, members: list[str]) -> None:
    """Stable tar/gzip metadata, with an explicit file allowlist."""
    output.parent.mkdir(parents=True, exist_ok=True)
    with (
        output.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed,
        tarfile.open(
            fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT
        ) as archive,
    ):
        for name in sorted(members):
            relative = Path(name)
            path = root / relative
            if relative.is_absolute() or ".." in relative.parts or path.is_symlink():
                raise ValueError("Archive members must be ordinary relative files")
            if not path.is_file():
                raise ValueError(f"Missing archive member: {name}")
            info = tarfile.TarInfo(relative.as_posix())
            info.size = path.stat().st_size
            info.mode = 0o755 if path.stat().st_mode & 0o111 else 0o644
            with path.open("rb") as stream:
                archive.addfile(info, stream)
