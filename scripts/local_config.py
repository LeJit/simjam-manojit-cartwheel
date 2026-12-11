import argparse
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
FAMILY = "hackathons:simjam-manojit-cartwheel"


def resources(executable: Path, assets: Path) -> dict[str, Any]:
    return {
        "modules": [
            {
                "name": "cartwheel",
                "type": "local",
                "executable_path": str(executable.resolve()),
            }
        ],
        "components": [
            {
                "name": "pelvis-imu",
                "api": "rdk:component:movement_sensor",
                "model": FAMILY + ":imu",
                "attributes": {"world": "sim-world"},
            },
            {
                "name": "sim-world",
                "api": "rdk:component:generic",
                "model": FAMILY + ":world",
                "attributes": {"asset_root": str(assets.resolve()), "clip": "original"},
            },
            {
                "name": "scene-cam",
                "api": "rdk:component:camera",
                "model": FAMILY + ":camera",
                "attributes": {"world": "sim-world"},
            },
        ],
        "services": [
            {
                "name": "simjam-test",
                "api": "rdk:service:generic",
                "model": FAMILY + ":simjam-test",
                "attributes": {"world": "sim-world"},
            }
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a local-only review config")
    parser.add_argument("--executable", type=Path, default=ROOT / "dist/main")
    parser.add_argument("--assets", type=Path, default=ROOT / ".local/assets")
    parser.add_argument("--port", type=int, default=8093)
    parser.add_argument("--output", type=Path, default=ROOT / ".local/machine.json")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Use an unprivileged local port")
    config = resources(args.executable, args.assets)
    config["network"] = {"bind_address": f"127.0.0.1:{args.port}"}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(config, indent=2) + "\n")
    print(args.output)


if __name__ == "__main__":
    main()
