"""Local Viam module: simulation controls, RGB camera and Sim Jam replay test."""

import asyncio
import threading
from collections.abc import Mapping, Sequence
from concurrent.futures import Future
from pathlib import Path
from typing import Any, ClassVar, TypeVar, cast

from viam.components.camera import Camera
from viam.components.generic import Generic
from viam.components.movement_sensor import MovementSensor
from viam.errors import NotSupportedError
from viam.media.video import CameraMimeType, NamedImage
from viam.module.module import Module
from viam.proto.app.robot import ComponentConfig
from viam.proto.common import (
    GeoPoint,
    Orientation,
    ResourceName,
    ResponseMetadata,
    Vector3,
)
from viam.resource.base import ResourceBase
from viam.resource.registry import Registry, ResourceCreatorRegistration
from viam.resource.types import Model, ModelFamily
from viam.services.generic import Generic as GenericService
from viam.spatialmath import Quaternion
from viam.utils import SensorReading, ValueTypes

from replay.runtime import SimulationRuntime

FAMILY = ModelFamily("hackathons", "simjam-manojit-cartwheel")

T = TypeVar("T")
RUNTIMES: dict[str, SimulationRuntime] = {}
RUNTIME_LOCK = threading.Lock()


async def wait_for(future: Future[T], timeout: float | None = None) -> T:
    return await asyncio.wait_for(asyncio.wrap_future(future), timeout=timeout or 10)


def simulation_name(config: ComponentConfig) -> str:
    field = config.attributes.fields.get("world")
    name = field.string_value if field is not None else "sim-world"
    if not name:
        raise ValueError("A world resource name is required")
    return name


def dependency_config(config: ComponentConfig) -> tuple[list[str], list[str]]:
    return [f"{Generic.API}/{simulation_name(config)}"], []


def runtime_for(name: str) -> SimulationRuntime:
    with RUNTIME_LOCK:
        if name not in RUNTIMES:
            raise RuntimeError(f"Simulation resource is not ready: {name}")
        return RUNTIMES[name]


class Simulation(Generic):
    MODEL: ClassVar[Model] = Model(FAMILY, "world")

    def __init__(self, name: str, runtime: SimulationRuntime) -> None:
        super().__init__(name)
        self.runtime = runtime

    @classmethod
    def new(
        cls, config: ComponentConfig, dependencies: Mapping[ResourceName, ResourceBase]
    ) -> "Simulation":
        field = config.attributes.fields.get("asset_root")
        root = field.string_value if field is not None else ""
        if not root:
            raise ValueError("asset_root must point to the prepared asset package")
        selected = config.attributes.fields.get("clip")
        clip = selected.string_value if selected is not None else "original"
        runtime = SimulationRuntime(Path(root), clip)
        with RUNTIME_LOCK:
            if config.name in RUNTIMES:
                runtime.close()
                raise ValueError(f"Duplicate simulation name: {config.name}")
            RUNTIMES[config.name] = runtime
        return cls(config.name, runtime)

    async def do_command(
        self,
        command: Mapping[str, ValueTypes],
        *,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> Mapping[str, ValueTypes]:
        name = command.get("command")
        if not isinstance(name, str):
            raise TypeError("A string command field is required")
        return await wait_for(self.runtime.command(name, command), timeout)

    async def close(self) -> None:
        with RUNTIME_LOCK:
            if RUNTIMES.get(self.name) is self.runtime:
                del RUNTIMES[self.name]
        await asyncio.to_thread(self.runtime.close)


class SceneCamera(Camera):
    MODEL: ClassVar[Model] = Model(FAMILY, "camera")

    def __init__(self, name: str, simulation: str) -> None:
        super().__init__(name)
        self.simulation = simulation

    @classmethod
    def new(
        cls, config: ComponentConfig, dependencies: Mapping[ResourceName, ResourceBase]
    ) -> "SceneCamera":
        name = simulation_name(config)
        runtime_for(name)
        return cls(config.name, name)

    async def get_images(
        self,
        *,
        filter_source_names: Sequence[str] | None = None,
        extra: dict[str, Any] | None = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> tuple[Sequence[NamedImage], ResponseMetadata]:
        if filter_source_names and "color" not in filter_source_names:
            raise ValueError("The scene camera only provides source 'color'")
        png, captured = await wait_for(runtime_for(self.simulation).capture(), timeout)
        metadata = ResponseMetadata()
        metadata.captured_at.FromDatetime(captured)
        return [NamedImage("color", png, CameraMimeType.PNG)], metadata

    async def get_properties(
        self, *, timeout: float | None = None, **kwargs: Any
    ) -> Camera.Properties:
        return Camera.Properties(supports_pcd=False, mime_types=["image/png"])

    async def get_point_cloud(
        self,
        *,
        extra: dict[str, Any] | None = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> tuple[bytes, str]:
        raise NotSupportedError(
            "This camera provides RGB images, not depth or point clouds"
        )


class PelvisIMU(MovementSensor):
    MODEL: ClassVar[Model] = Model(FAMILY, "imu")

    def __init__(self, name: str, world: str) -> None:
        super().__init__(name)
        self.world = world

    @classmethod
    def new(
        cls, config: ComponentConfig, dependencies: Mapping[ResourceName, ResourceBase]
    ) -> "PelvisIMU":
        world = simulation_name(config)
        runtime_for(world)
        return cls(config.name, world)

    async def snapshot(self, timeout: float | None) -> dict[str, ValueTypes]:
        return await wait_for(runtime_for(self.world).command("imu", {}), timeout)

    async def get_orientation(
        self,
        *,
        extra: dict[str, Any] | None = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> Orientation:
        q = cast(list[float], (await self.snapshot(timeout))["orientation_wxyz"])
        # Viam Orientation is its orientation-vector representation, not an
        # axis-angle quaternion vector. The SDK bridge converts theta to degrees.
        return Quaternion(q[0], q[1], q[2], q[3]).to_orientation_vector().to_proto()

    async def get_angular_velocity(
        self,
        *,
        extra: dict[str, Any] | None = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> Vector3:
        velocity = cast(
            list[float], (await self.snapshot(timeout))["angular_velocity_deg_s"]
        )
        return Vector3(x=velocity[0], y=velocity[1], z=velocity[2])

    async def get_properties(
        self,
        *,
        extra: dict[str, Any] | None = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> MovementSensor.Properties:
        return MovementSensor.Properties(
            orientation_supported=True,
            angular_velocity_supported=True,
            linear_acceleration_supported=False,
            position_supported=False,
            compass_heading_supported=False,
            linear_velocity_supported=False,
        )

    async def get_readings(
        self,
        *,
        extra: dict[str, Any] | None = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> Mapping[str, SensorReading]:
        return await self.snapshot(timeout)

    async def get_position(
        self,
        *,
        extra: dict[str, Any] | None = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> tuple[GeoPoint, float]:
        raise NotSupportedError("GPS position is not modeled")

    async def get_linear_velocity(
        self,
        *,
        extra: dict[str, Any] | None = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> Vector3:
        raise NotSupportedError("Only orientation and angular velocity are supported")

    async def get_linear_acceleration(
        self,
        *,
        extra: dict[str, Any] | None = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> Vector3:
        raise NotSupportedError("Physical accelerometer specific force is not modeled")

    async def get_compass_heading(
        self,
        *,
        extra: dict[str, Any] | None = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> float:
        raise NotSupportedError("Magnetic compass heading is not modeled")

    async def get_accuracy(
        self,
        *,
        extra: dict[str, Any] | None = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> MovementSensor.Accuracy:
        raise NotSupportedError(
            "Replay state has no hardware-calibrated sensor accuracy"
        )


class SimJamTest(GenericService):
    MODEL: ClassVar[Model] = Model(FAMILY, "simjam-test")

    def __init__(self, name: str, simulation: str) -> None:
        super().__init__(name)
        self.simulation = simulation
        self.run_lock = asyncio.Lock()

    @classmethod
    def new(
        cls, config: ComponentConfig, dependencies: Mapping[ResourceName, ResourceBase]
    ) -> "SimJamTest":
        name = simulation_name(config)
        runtime_for(name)
        return cls(config.name, name)

    async def do_command(
        self,
        command: Mapping[str, ValueTypes],
        *,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> Mapping[str, ValueTypes]:
        action = command.get("command")
        runtime = runtime_for(self.simulation)
        if action in ("list_clips", "select_clip"):
            return await wait_for(runtime.command(str(action), command), timeout)
        if action == "status":
            return await wait_for(runtime.command("result", {}), timeout)
        if action == "reset":
            await wait_for(runtime.command("reset", {}), timeout)
            return {"reset": True}
        if action not in ("run", "test_rotation"):
            raise ValueError(
                "Use reset, run, test_rotation, status, list_clips or select_clip"
            )
        if self.run_lock.locked():
            raise ValueError("A replay test is already running")
        async with self.run_lock:
            arguments = dict(command)
            if action == "test_rotation":
                arguments["require_rotation"] = True
            started = await wait_for(runtime.command("run", arguments), timeout)
            generation = started["generation"]

            async def poll() -> dict[str, ValueTypes]:
                while True:
                    status = await wait_for(runtime.command("status", {}))
                    if status["generation"] != generation:
                        return {
                            "state": "interrupted",
                            "passed": False,
                            "summary": "Replay test interrupted by another control command.",
                            "physics_validated": False,
                        }
                    result = cast(dict[str, ValueTypes], status["last_run"])
                    if result.get("state") != "running":
                        return result
                    await asyncio.sleep(0.05)

            try:
                return await asyncio.wait_for(poll(), timeout=timeout or 30)
            except (TimeoutError, asyncio.CancelledError):
                await wait_for(runtime.command("cancel_run", {}))
                raise


def register_models() -> None:
    Registry.register_resource_creator(
        Generic.API, Simulation.MODEL, ResourceCreatorRegistration(Simulation.new)
    )
    Registry.register_resource_creator(
        Camera.API,
        SceneCamera.MODEL,
        ResourceCreatorRegistration(SceneCamera.new, dependency_config),
    )
    Registry.register_resource_creator(
        MovementSensor.API,
        PelvisIMU.MODEL,
        ResourceCreatorRegistration(PelvisIMU.new, dependency_config),
    )
    Registry.register_resource_creator(
        GenericService.API,
        SimJamTest.MODEL,
        ResourceCreatorRegistration(SimJamTest.new, dependency_config),
    )


async def main() -> None:
    register_models()
    try:
        await Module.run_from_registry()
    finally:
        with RUNTIME_LOCK:
            runtimes = list(RUNTIMES.values())
            RUNTIMES.clear()
        for runtime in runtimes:
            await asyncio.to_thread(runtime.close)


if __name__ == "__main__":
    asyncio.run(main())
