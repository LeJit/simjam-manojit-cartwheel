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
from PIL import Image, ImageDraw
from viam.utils import ValueTypes

from replay.assets import AssetStore
from replay.core import Playback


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
        if (
            self.last_run["state"] == "running"
            and self.engine.time >= self.engine.duration
        ):
            self.last_run = {
                "state": "completed",
                "passed": True,
                "clip": self.engine.clip,
                "summary": "Kinematic G1 replay completed; dynamic execution is not validated.",
                "mode": "kinematic_reference_replay",
                "physics_validated": False,
                "metrics": {
                    "run_time_seconds": now - self.run_started_at,
                    "clip_duration_seconds": self.engine.duration,
                    "frames": len(self.engine.qpos),
                    "landmark_rmse_m": self.engine.metadata["landmark_rmse_m"],
                    "reference_valid": True,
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
        if name in ("reset", "stop", "load"):
            self.looping = False
            self.loop_count = 0
            self.engine.reset()
            self.generation += 1
            self.last_run = self.not_run()
            return {"reset": True, **self.status()}
        if name == "run":
            if self.last_run["state"] == "running":
                raise ValueError("A replay test is already running")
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
