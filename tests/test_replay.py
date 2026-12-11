import asyncio
import json
from collections.abc import Mapping
from concurrent.futures import Future
from pathlib import Path

import numpy as np
import pytest
from viam.utils import ValueTypes

from models import simjam_test as models
from replay.assets import AssetStore
from replay.core import Playback, validate_arrays
from replay.runtime import PlaybackSession
from scripts.build_module import validate_manifest
from scripts.prepare_assets import sanitize_trajectory


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def test_manifest_and_model_identity() -> None:
    validate_manifest()
    assert str(models.Simulation.MODEL) == "hackathons:simjam-manojit-cartwheel:world"
    assert str(models.SceneCamera.MODEL).endswith(":camera")
    assert str(models.SimJamTest.MODEL).endswith(":simjam-test")


def test_select_run_and_single_pass(assets: AssetStore) -> None:
    clock = Clock()
    session = PlaybackSession(Playback(assets), clock)
    listed = session.command("list_clips", {})
    assert listed["selected"] == "original"
    session.command("play", {"loop": True})
    session.command("run", {"clip": "failed-front-flip"})
    assert session.engine.clip == "failed-front-flip" and not session.looping
    clock.now = 0.2
    result = session.command("result", {})
    assert result["passed"] is True and result["physics_validated"] is False
    assert result["clip"] == "failed-front-flip"
    assert not session.engine.playing


def test_loop_pause_reset_and_seek(assets: AssetStore) -> None:
    clock = Clock()
    session = PlaybackSession(Playback(assets), clock)
    session.command("play", {"loop": True})
    clock.now = 0.35
    assert session.command("status", {})["loop_count"] == 3
    assert session.engine.time == pytest.approx(0.05)
    assert session.command("pause", {})["loop"] is False
    clock.now = 3
    assert session.command("status", {})["time"] == pytest.approx(0.05)
    session.command("seek", {"seconds": 0.08})
    assert session.engine.time == pytest.approx(0.08)
    session.command("reset", {})
    assert session.engine.time == 0
    assert not session.engine.playing


@pytest.mark.parametrize("name", ["../../private", "absent", ""])
def test_unknown_clip_preserves_scene(assets: AssetStore, name: str) -> None:
    session = PlaybackSession(Playback(assets))
    old = session.engine
    with pytest.raises(ValueError):
        session.command("select_clip", {"clip": name})
    assert session.engine is old


def test_asset_corruption_and_path_guard(assets: AssetStore) -> None:
    with pytest.raises(ValueError):
        assets.path("../escape")
    with pytest.raises(ValueError):
        assets.path("/absolute")
    assets.clip_path("original").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="checksum"):
        assets.clip_path("original")
    with pytest.raises(ValueError, match="checksum"):
        AssetStore(assets.root)


def test_trajectory_validation(assets: AssetStore) -> None:
    engine = Playback(assets)
    bad = engine.qpos.copy()
    bad[0, -1] = 2
    with pytest.raises(ValueError, match="limits"):
        validate_arrays(engine.model, bad, engine.qvel, engine.timestamps)
    bad[0, -1] = np.nan
    with pytest.raises(ValueError, match="Non-finite"):
        validate_arrays(engine.model, bad, engine.qvel, engine.timestamps)


class FakeRuntime:
    def __init__(self, session: PlaybackSession) -> None:
        self.session = session

    def command(
        self, name: str, arguments: Mapping[str, ValueTypes]
    ) -> Future[dict[str, ValueTypes]]:
        future: Future[dict[str, ValueTypes]] = Future()
        try:
            future.set_result(self.session.command(name, arguments))
        except (RuntimeError, ValueError) as exc:
            future.set_exception(exc)
        return future


def test_service_selection_and_interruption(
    assets: AssetStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = PlaybackSession(Playback(assets))
    runtime = FakeRuntime(session)
    monkeypatch.setattr(models, "runtime_for", lambda name: runtime)

    async def check() -> None:
        service = models.SimJamTest("simjam-test", "sim-world")
        await service.do_command(
            {"command": "select_clip", "clip": "failed-front-flip"}
        )
        assert session.engine.clip == "failed-front-flip"
        task = asyncio.create_task(service.do_command({"command": "run"}, timeout=1))
        await asyncio.sleep(0.01)
        await service.do_command({"command": "reset"})
        assert (await task)["passed"] is False
        result = await service.do_command(
            {"command": "run", "clip": "original"}, timeout=1
        )
        assert result["passed"] is True and result["clip"] == "original"

    asyncio.run(check())


def test_public_trajectory_excludes_private_arrays(tmp_path: Path) -> None:
    source, target = tmp_path / "source.npz", tmp_path / "public.npz"
    qpos = np.zeros((3, 36))
    qpos[:, 3] = 1
    np.savez_compressed(
        source,
        qpos=qpos,
        qvel=np.zeros((3, 35)),
        timestamps=np.arange(3) / 30,
        source_points=np.ones((3, 52, 3)),
        source_bones=np.array(["private-bone"]),
        metadata=json.dumps(
            {
                "model_sha256": "approved-model",
                "fps": 30,
                "landmark_rmse_m": 0.1,
                "source": "private.fbx",
                "batch_id": "private-job",
            }
        ),
    )
    sanitize_trajectory(source, target, "approved-model", "Public clip")
    with np.load(target, allow_pickle=False) as clip:
        assert set(clip.files) == {"qpos", "qvel", "timestamps", "metadata"}
        meta = json.loads(str(clip["metadata"]))
        assert "source" not in meta and "batch_id" not in meta
