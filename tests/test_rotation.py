import asyncio
import math
from collections.abc import Mapping

import mujoco
import numpy as np
import pytest
from viam.errors import NotSupportedError

from models import simjam_test as models
from replay.assets import AssetStore
from replay.core import Playback
from replay.rotation import RotationMonitor, multiply
from replay.runtime import PlaybackSession
from tests.test_replay import Clock, FakeRuntime


def quaternion(degrees: float, axis: int = 1) -> np.ndarray:
    q = np.zeros(4)
    q[0] = math.cos(math.radians(degrees) / 2)
    q[axis + 1] = math.sin(math.radians(degrees) / 2)
    return q


def monitor_angles(angles: list[float], axis: str = "pitch") -> dict:
    monitor = RotationMonitor(axis)
    for i, degrees in enumerate(angles):
        monitor.observe(quaternion(degrees), i / 30)
    return monitor.report()


def test_full_turn_with_identical_endpoint_orientations() -> None:
    result = monitor_angles(list(range(0, 361, 15)))
    assert result["passed"] and result["inverted_seen"]
    assert result["axis_excursion_degrees"] == pytest.approx(360)
    assert result["final_tilt_degrees"] == pytest.approx(0)
    assert result["landing_validated"] is False
    assert result["physics_validated"] is False


def test_endpoint_only_does_not_prove_rotation() -> None:
    assert not monitor_angles([0, 360])["passed"]


def test_partial_rocking_is_not_a_full_turn() -> None:
    result = monitor_angles([0, 170, 0, 170, 0])
    assert result["axis_excursion_degrees"] == pytest.approx(170)
    assert not result["passed"]


def test_partial_turn_and_yaw_do_not_pass_pitch() -> None:
    assert not monitor_angles(list(range(0, 301, 15)))["passed"]
    monitor = RotationMonitor("pitch")
    yaw = RotationMonitor("yaw")
    for i, degrees in enumerate(range(0, 361, 15)):
        q = quaternion(degrees, axis=2)
        monitor.observe(q, i / 30)
        yaw.observe(q, i / 30)
    assert not monitor.report()["passed"]
    assert yaw.report()["passed"]


def test_quaternion_sign_flips_and_initial_heading() -> None:
    monitor = RotationMonitor()
    heading = quaternion(90, axis=2)
    for i, degrees in enumerate(range(0, 361, 15)):
        q = multiply(heading, quaternion(degrees))
        monitor.observe(q * (-1 if i % 2 else 1), i / 30)
    assert monitor.report()["axis_excursion_degrees"] == pytest.approx(360)
    assert monitor.report()["passed"]


def test_undersampled_half_turn_is_rejected() -> None:
    result = monitor_angles([0, 180, 360])
    assert not result["sampling_valid"] and not result["passed"]


def test_invalid_axis_and_quaternion() -> None:
    with pytest.raises(ValueError):
        RotationMonitor("unknown")
    with pytest.raises(ValueError):
        RotationMonitor().observe(np.zeros(4), 0)


def test_run_samples_every_frame_even_without_polling(assets: AssetStore) -> None:
    clock = Clock()
    session = PlaybackSession(Playback(assets), clock)
    session.command("run", {})
    clock.now = 10
    result = session.command("result", {})
    assert result["passed"] is True
    assert result["rotation_verified"] is False
    metrics = result["metrics"]
    assert isinstance(metrics, Mapping)
    rotation = metrics["rotation"]
    assert isinstance(rotation, Mapping)
    assert rotation["sample_count"] == len(session.engine.qpos)
    session.command("run", {"require_rotation": True})
    clock.now += 10
    assert session.command("result", {})["passed"] is False


def test_sensor_units_capabilities_and_conversion(
    assets: AssetStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = Playback(assets)
    engine.data.qvel[4] = math.pi / 2
    mujoco.mj_forward(engine.model, engine.data)
    session = PlaybackSession(engine)
    runtime = FakeRuntime(session)
    monkeypatch.setattr(models, "runtime_for", lambda _: runtime)

    async def check() -> None:
        sensor = models.PelvisIMU("pelvis-imu", "sim-world")
        properties = await sensor.get_properties()
        assert (
            properties.orientation_supported and properties.angular_velocity_supported
        )
        assert (
            not properties.position_supported
            and not properties.linear_acceleration_supported
        )
        angular = await sensor.get_angular_velocity()
        assert angular.y == pytest.approx(90)
        orientation = await sensor.get_orientation()
        assert orientation.o_z == pytest.approx(1)
        assert orientation.theta == pytest.approx(0)
        readings = await sensor.get_readings()
        assert readings["physics_validated"] is False
        assert readings["sample_source"] == "kinematic_replay"
        with pytest.raises(NotSupportedError):
            await sensor.get_position()
        with pytest.raises(NotSupportedError):
            await sensor.get_linear_acceleration()
        with pytest.raises(NotSupportedError):
            await sensor.get_accuracy()

    asyncio.run(check())


def test_service_rotation_test_is_not_plain_replay(
    assets: AssetStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = PlaybackSession(Playback(assets))
    monkeypatch.setattr(models, "runtime_for", lambda _: FakeRuntime(session))

    async def check() -> None:
        service = models.SimJamTest("test", "sim-world")
        result = await service.do_command({"command": "test_rotation"}, timeout=1)
        assert result["passed"] is False
        assert result["test_kind"] == "rotation"
        assert result["physics_validated"] is False

    asyncio.run(check())
