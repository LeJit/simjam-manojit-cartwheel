"""Single-owner MuJoCo runtime for Viam; the Part 1 engine stays independent."""

import math
import time
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import cast

import mujoco
import numpy as np
from PIL import Image, ImageDraw
from viam.utils import ValueTypes

from replay.assets import AssetStore
from replay.core import Playback
from replay.rotation import RotationMonitor


def camera() -> mujoco.MjvCamera:
    cam = mujoco.MjvCamera()
    cam.azimuth, cam.elevation, cam.distance = 135, -18, 3.0
    return cam


class PlaybackSession:
    """All methods, including GL creation/destruction, run on one worker thread."""

    def __init__(
        self, engine: Playback, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.engine = engine
        self.clock = clock
        self.updated_at = clock()
        self.renderer: mujoco.Renderer | None = None
        self.closed = False
        self.generation = 0
        self.looping = False
        self.loop_count = 0
        self.last_run: dict[str, ValueTypes] = self.not_run()
        self.run_started_at = 0.0
        self.rotation: RotationMonitor | None = None
        self.rotation_data: mujoco.MjData | None = None
        self.next_rotation_sample = 0
        self.require_rotation = False

    @staticmethod
    def not_run() -> dict[str, ValueTypes]:
        return {
            "state": "not_run",
            "passed": None,
            "summary": "No replay test has run.",
            "physics_validated": False,
            "mode": "kinematic_reference_replay",
        }

    def tick(self) -> None:
        if self.closed:
            raise RuntimeError("Simulation is closed")
        now = self.clock()
        elapsed = max(0.0, now - self.updated_at)
        if self.looping and self.engine.playing:
            # Preserve overshoot even if no camera/control requests arrive for
            # several cycles; do not wait at the endpoint or accumulate drift.
            total = self.engine.time + elapsed
            self.loop_count += int(total // self.engine.duration)
            self.engine.seek(total % self.engine.duration)
        else:
            self.engine.advance(elapsed)
        self.updated_at = now
        if self.last_run["state"] == "running":
            self.sample_rotation()
        if (
            self.last_run["state"] == "running"
            and self.engine.time >= self.engine.duration
        ):
            rotation = self.rotation.report() if self.rotation is not None else {}
            rotation_passed = bool(rotation.get("passed", False))
            self.last_run = {
                "state": "completed",
                "passed": rotation_passed if self.require_rotation else True,
                "test_kind": "rotation" if self.require_rotation else "replay",
                "rotation_verified": rotation_passed,
                "clip": self.engine.clip,
                "summary": (
                    f"Replay complete; {rotation.get('axis', 'pitch')} rotation criterion "
                    f"{'met' if rotation_passed else 'not met'}. Landing/dynamics not validated."
                ),
                "mode": "kinematic_reference_replay",
                "physics_validated": False,
                "metrics": {
                    "run_time_seconds": now - self.run_started_at,
                    "clip_duration_seconds": self.engine.duration,
                    "frames": len(self.engine.qpos),
                    "landmark_rmse_m": self.engine.metadata["landmark_rmse_m"],
                    "reference_valid": True,
                    "rotation": rotation,
                },
            }

    def status(self) -> dict[str, ValueTypes]:
        return {
            **self.engine.status(),
            "clip": self.engine.clip,
            "generation": self.generation,
            "loop": self.looping,
            "loop_count": self.loop_count,
            "physics_validated": False,
            "last_run": dict(self.last_run),
        }

    def command(
        self, name: str, arguments: Mapping[str, ValueTypes]
    ) -> dict[str, ValueTypes]:
        self.tick()
        if name == "list_clips":
            return {
                "clips": cast(list[ValueTypes], self.engine.assets.list_clips()),
                "selected": self.engine.clip,
            }
        if name == "select_clip":
            self.select_clip(arguments.get("clip"))
            return self.status()
        if name == "status":
            return self.status()
        if name == "result":
            return dict(self.last_run)
        if name == "imu":
            return self.imu()
        if name in ("reset", "stop", "load"):
            self.looping = False
            self.loop_count = 0
            self.engine.reset()
            self.generation += 1
            self.last_run = self.not_run()
            self.rotation = None
            self.rotation_data = None
            return {"reset": True, **self.status()}
        if name == "run":
            if self.last_run["state"] == "running":
                raise ValueError("A replay test is already running")
            axis = arguments.get("rotation_axis", "pitch")
            require = arguments.get("require_rotation", False)
            if not isinstance(axis, str) or not isinstance(require, bool):
                raise ValueError(
                    "rotation_axis must be a string and require_rotation a boolean"
                )
            monitor = RotationMonitor(axis)
            if "clip" in arguments:
                self.select_clip(arguments["clip"])
            self.looping = False
            self.loop_count = 0
            self.engine.reset()
            self.engine.play()
            self.generation += 1
            self.run_started_at = self.clock()
            self.updated_at = self.run_started_at
            self.last_run = {
                "state": "running",
                "passed": None,
                "summary": "Replaying the G1 clip.",
                "mode": "kinematic_reference_replay",
                "physics_validated": False,
            }
            self.rotation = monitor
            self.rotation_data = mujoco.MjData(self.engine.model)
            self.next_rotation_sample = 0
            self.require_rotation = require
            self.sample_rotation()
        elif name == "play":
            loop = arguments.get("loop", False)
            if not isinstance(loop, bool):
                raise ValueError("play loop must be a boolean")
            if loop and self.last_run["state"] == "running":
                raise ValueError(
                    "Cannot enable looping during a single-run replay test"
                )
            self.looping = loop
            self.loop_count = 0
            self.engine.play()
        elif name == "pause":
            self.looping = False
            self.engine.pause()
        elif name == "seek":
            seconds = arguments.get("seconds")
            if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
                raise ValueError("seek requires a numeric seconds field")
            if not math.isfinite(seconds):
                raise ValueError("seek seconds must be finite")
            self.engine.seek(float(seconds))
            self.generation += 1
            if self.last_run["state"] == "running":
                self.last_run = {
                    "state": "interrupted",
                    "passed": False,
                    "summary": "Replay test interrupted by seek.",
                    "physics_validated": False,
                }
        elif name == "cancel_run":
            self.looping = False
            self.engine.pause()
            self.last_run = {
                "state": "interrupted",
                "passed": False,
                "summary": "Replay test cancelled or timed out.",
                "physics_validated": False,
            }
        else:
            raise ValueError(f"Unsupported command: {name}")
        return self.status()

    def select_clip(self, name: ValueTypes) -> None:
        if not isinstance(name, str):
            raise ValueError("clip must be one of the IDs returned by list_clips")
        # Validate the candidate before discarding the working scene.
        candidate = Playback(self.engine.assets, name)
        if self.renderer is not None:
            self.renderer.close()
            self.renderer = None
        self.engine = candidate
        self.updated_at = self.clock()
        self.looping, self.loop_count = False, 0
        self.generation += 1
        self.last_run = self.not_run()
        self.rotation = None
        self.rotation_data = None

    def imu(self) -> dict[str, ValueTypes]:
        body = self.engine.model.body("pelvis").id
        velocity = np.zeros(6)
        mujoco.mj_objectVelocity(
            self.engine.model,
            self.engine.data,
            mujoco.mjtObj.mjOBJ_BODY,
            body,
            velocity,
            1,
        )
        return {
            "orientation_wxyz": self.engine.data.xquat[body].tolist(),
            "angular_velocity_deg_s": np.rad2deg(velocity[:3]).tolist(),
            "orientation_frame": "world",
            "angular_velocity_frame": "pelvis",
            "sample_time_seconds": float(self.engine.data.time),
            "sample_source": "kinematic_replay",
            "physics_validated": False,
        }

    def sample_rotation(self) -> None:
        if self.rotation is None or self.rotation_data is None:
            return
        body = self.engine.model.body("pelvis").id
        end = int(
            np.searchsorted(self.engine.timestamps, self.engine.time, side="right")
        )
        while self.next_rotation_sample < end:
            index = self.next_rotation_sample
            data = self.rotation_data
            data.qpos[:] = self.engine.qpos[index]
            data.qvel[:] = self.engine.qvel[index]
            mujoco.mj_forward(self.engine.model, data)
            velocity = np.zeros(6)
            mujoco.mj_objectVelocity(
                self.engine.model,
                data,
                mujoco.mjtObj.mjOBJ_BODY,
                body,
                velocity,
                1,
            )
            self.rotation.observe(
                data.xquat[body],
                float(self.engine.timestamps[index]),
                float(np.linalg.norm(velocity[:3])),
            )
            self.next_rotation_sample += 1

    def capture(self) -> tuple[bytes, datetime]:
        self.tick()
        if self.renderer is None:
            self.renderer = mujoco.Renderer(self.engine.model, height=480, width=640)
        cam = camera()
        cam.distance = 3.0
        cam.lookat[:] = self.engine.data.qpos[:3] + [0, 0, -0.1]
        self.renderer.update_scene(self.engine.data, camera=cam)
        image = Image.fromarray(self.renderer.render())
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 0, 640, 44), fill=(12, 19, 28))
        draw.text(
            (8, 10),
            f"G1 replay | {self.engine.clip} | time={self.engine.time:.2f}s",
            fill=(240, 240, 250),
        )
        draw.text(
            (8, 27),
            "KINEMATIC REFERENCE - physical execution NOT validated",
            fill=(240, 240, 250),
        )
        output = BytesIO()
        image.save(output, format="PNG")
        return output.getvalue(), datetime.now(UTC)

    def close(self) -> None:
        if not self.closed:
            self.looping = False
            self.engine.pause()
            if self.renderer is not None:
                self.renderer.close()
            self.closed = True


class SimulationRuntime:
    """Serialize SDK requests onto the thread that owns MuJoCo and OpenGL."""

    def __init__(self, asset_root: Path, clip: str = "original") -> None:
        self.executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="g1-replay"
        )
        self.closed = False
        try:
            self.session = self.executor.submit(
                lambda: PlaybackSession(Playback(AssetStore(asset_root), clip))
            ).result(20)
        except BaseException:
            self.executor.shutdown(wait=True, cancel_futures=True)
            raise

    def command(
        self, name: str, arguments: Mapping[str, ValueTypes]
    ) -> Future[dict[str, ValueTypes]]:
        if self.closed:
            raise RuntimeError("Simulation is closed")
        return self.executor.submit(self.session.command, name, dict(arguments))

    def capture(self) -> Future[tuple[bytes, datetime]]:
        if self.closed:
            raise RuntimeError("Simulation is closed")
        return self.executor.submit(self.session.capture)

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            try:
                self.executor.submit(self.session.close).result(15)
            finally:
                self.executor.shutdown(wait=True, cancel_futures=True)
