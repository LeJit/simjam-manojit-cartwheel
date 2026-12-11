"""Run only the built artifact with relocated assets on a private local server."""

import asyncio
import json
import os
import shutil
import socket
import subprocess
import tarfile
import time
from collections.abc import Mapping
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
from PIL import Image
from viam.components.camera import Camera
from viam.components.generic import Generic
from viam.components.movement_sensor import MovementSensor
from viam.robot.client import RobotClient
from viam.rpc.dial import DialOptions
from viam.services.generic import Generic as GenericService

from .check_package import main as check_package
from .local_config import ROOT, resources
from .prepare_assets import sha256


def unpack(archive_path: Path, destination: Path) -> None:
    with tarfile.open(archive_path) as archive:
        for member in archive.getmembers():
            relative = Path(member.name)
            if not member.isfile() or relative.is_absolute() or ".." in relative.parts:
                raise ValueError("Unexpected archive entry")
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            stream = archive.extractfile(member)
            if stream is None:
                raise ValueError("Missing archive contents")
            with stream, target.open("wb") as output:
                shutil.copyfileobj(stream, output)
            target.chmod(member.mode & 0o777)


async def connect(address: str, deadline: float) -> RobotClient:
    host, port = address.split(":")
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, int(port)), timeout=0.2):
                break
        except OSError:
            await asyncio.sleep(0.2)
    return await asyncio.wait_for(
        RobotClient.at_address(
            address,
            RobotClient.Options(
                dial_options=DialOptions(
                    insecure=True,
                    disable_webrtc=True,
                )
            ),
        ),
        timeout=10,
    )


async def verify(address: str, evidence: Path) -> dict[str, Any]:
    deadline = time.monotonic() + 90
    client = await connect(address, deadline)
    try:
        while True:
            try:
                world = Generic.from_robot(client, "sim-world")
                camera = Camera.from_robot(client, "scene-cam")
                test = GenericService.from_robot(client, "simjam-test")
                imu = MovementSensor.from_robot(client, "pelvis-imu")
                await world.do_command({"command": "status"}, timeout=3)
                break
            except Exception:
                if time.monotonic() >= deadline:
                    raise
                await asyncio.sleep(0.3)
                await client.refresh()
        listed = await test.do_command({"command": "list_clips"}, timeout=5)
        rows = listed["clips"]
        assert isinstance(rows, list)
        ids: set[str] = set()
        for row in rows:
            assert isinstance(row, Mapping)
            name = row.get("id")
            assert isinstance(name, str)
            ids.add(name)
        assert ids == {"original", "failed-front-flip"}
        results = {}
        for name, frames in (("original", 233), ("failed-front-flip", 142)):
            await test.do_command({"command": "select_clip", "clip": name}, timeout=10)
            properties = await imu.get_properties(timeout=5)
            assert (
                properties.orientation_supported
                and properties.angular_velocity_supported
            )
            orientation = await imu.get_orientation(timeout=10)
            angular = await imu.get_angular_velocity(timeout=5)
            assert np.isfinite(
                [
                    orientation.o_x,
                    orientation.o_y,
                    orientation.o_z,
                    orientation.theta,
                    angular.x,
                    angular.y,
                    angular.z,
                ]
            ).all()
            readings = await imu.get_readings(timeout=5)
            assert readings["physics_validated"] is False
            images, _ = await camera.get_images(
                filter_source_names=["color"], timeout=20
            )
            assert images[0].width == 640 and images[0].height == 480
            first = np.asarray(Image.open(BytesIO(images[0].data))).copy()
            (evidence / f"{name}-start.png").write_bytes(images[0].data)
            status = await world.do_command({"command": "status"}, timeout=5)
            duration = status["duration"]
            assert isinstance(duration, (int, float)) and duration > 0
            await world.do_command(
                {"command": "seek", "seconds": duration * 0.6}, timeout=5
            )
            images, _ = await camera.get_images(
                filter_source_names=["color"], timeout=20
            )
            second = np.asarray(Image.open(BytesIO(images[0].data)))
            # Ignore the time/clip overlay: actual rendered scene pixels must change.
            assert np.any(first[44:] != second[44:])
            (evidence / f"{name}-middle.png").write_bytes(images[0].data)
            assert (await test.do_command({"command": "reset"}, timeout=5))[
                "reset"
            ] is True
            result = await test.do_command({"command": "run", "clip": name}, timeout=30)
            assert result["passed"] is True and result["physics_validated"] is False
            metrics = result["metrics"]
            assert isinstance(metrics, Mapping)
            assert result["clip"] == name and metrics["frames"] == frames
            assert (await test.do_command({"command": "status"}, timeout=5))[
                "state"
            ] == "completed"
            results[name] = result
            rotation_result = await test.do_command(
                {"command": "test_rotation", "clip": name, "rotation_axis": "pitch"},
                timeout=30,
            )
            rotation_metrics = rotation_result["metrics"]
            assert isinstance(rotation_metrics, Mapping)
            rotation = rotation_metrics["rotation"]
            assert isinstance(rotation, Mapping)
            assert rotation["sample_count"] == frames
            assert (
                rotation["physics_validated"] is False
                and rotation["landing_validated"] is False
            )
            assert rotation_result["passed"] == rotation["passed"]
            results[name] = {**result, "rotation_test": rotation_result}
        await world.do_command({"command": "play", "loop": True}, timeout=5)
        await asyncio.sleep(5)
        looped = await world.do_command({"command": "status"}, timeout=5)
        count = looped["loop_count"]
        assert (
            isinstance(count, (int, float)) and count >= 1 and looped["playing"] is True
        )
        await world.do_command({"command": "pause"}, timeout=5)
        return {
            "clips": results,
            "loop_test": "passed",
            "camera_scene_changes": True,
            "relocated_binary_test": "passed",
            "physics_validated": False,
        }
    finally:
        await client.close()


def main() -> None:
    check_package()
    evidence = ROOT / ".local/verification"
    evidence.mkdir(parents=True, exist_ok=True)
    server_binary = shutil.which("viam-server")
    if server_binary is None:
        raise RuntimeError("Install viam-server first (tested: v1.11.2)")
    with TemporaryDirectory(prefix="sj-review-") as temporary:
        work = Path(temporary).resolve()
        unpack(ROOT / "dist/archive.tar.gz", work / "module")
        unpack(ROOT / "dist/simjam-assets-0.0.1.tar.gz", work / "assets")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        config = resources(work / "module/dist/main", work / "assets")
        config["network"] = {"bind_address": f"127.0.0.1:{port}"}
        path = work / "machine.json"
        path.write_text(json.dumps(config, indent=2))
        env = os.environ.copy()
        for name in list(env):
            if name.startswith(
                ("CONDA_", "PIXI_", "VIAM_", "CARTWHEEL_", "PYTHON", "DYLD_")
            ) or name in ("VIRTUAL_ENV", "LD_LIBRARY_PATH"):
                env.pop(name, None)
        (work / "home").mkdir()
        env.update(
            HOME=str(work / "home"),
            VIAM_HOME=str(work / "viam-home"),
            PATH="/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin",
            TMPDIR="/tmp",
        )
        log_path = evidence / "viam-server.log"
        with log_path.open("w") as log:
            server = subprocess.Popen(
                [server_binary, "-config", str(path), "-disable-mdns", "-ftdc=false"],
                cwd=work,
                env=env,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
            try:
                result = asyncio.run(verify(f"127.0.0.1:{port}", evidence))
            except BaseException:
                print(f"Package verification failed; log: {log_path}", flush=True)
                raise
            finally:
                server.terminate()
                try:
                    server.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)
        result.update(
            module_sha256=sha256(ROOT / "dist/archive.tar.gz"),
            assets_sha256=sha256(ROOT / "dist/simjam-assets-0.0.1.tar.gz"),
        )
        (evidence / "results.json").write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
