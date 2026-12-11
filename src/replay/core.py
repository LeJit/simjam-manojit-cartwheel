"""Shared model, trajectory and deterministic playback primitives."""

import hashlib
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import cast

import mujoco
import numpy as np
from numpy.typing import ArrayLike

from replay.assets import AssetStore
from replay.types import FloatArray, IndexArray, MotionMetadata, PlaybackStatus


def required_element(parent: ET.Element, tag: str) -> ET.Element:
    element = parent.find(tag)
    if element is None:
        raise ValueError(f"Required MJCF element is missing: {tag}")
    return element


def load_model(model_path: Path) -> mujoco.MjModel:
    """Add a floor and lighting without changing the pinned upstream model."""
    tree = ET.parse(model_path)
    root = tree.getroot()
    required_element(root, "compiler").set("meshdir", str(model_path.parent / "assets"))
    required_element(root, "option").set("timestep", "0.002")
    asset = required_element(root, "asset")
    ET.SubElement(
        asset,
        "texture",
        name="ground",
        type="2d",
        builtin="checker",
        rgb1=".17 .22 .28",
        rgb2=".23 .29 .35",
        width="512",
        height="512",
    )
    ET.SubElement(
        asset,
        "material",
        name="ground",
        texture="ground",
        texrepeat="4 4",
        reflectance=".1",
    )
    world = required_element(root, "worldbody")
    ET.SubElement(
        world,
        "geom",
        name="floor",
        type="plane",
        size="0 0 .1",
        material="ground",
        friction=".9 .02 .002",
    )
    ET.SubElement(world, "light", pos="0 -3 5", dir="0 .4 -1", diffuse=".8 .8 .8")
    visual = root.find("visual")
    if visual is None:
        visual = ET.SubElement(root, "visual")
    ET.SubElement(visual, "global", offwidth="1280", offheight="720")
    return mujoco.MjModel.from_xml_string(ET.tostring(root, encoding="unicode"))


def joint_layout(model: mujoco.MjModel) -> tuple[IndexArray, IndexArray, IndexArray]:
    ids = np.flatnonzero(
        np.isin(
            model.jnt_type, [mujoco.mjtJoint.mjJNT_HINGE, mujoco.mjtJoint.mjJNT_SLIDE]
        )
    )
    return ids, model.jnt_qposadr[ids], model.jnt_dofadr[ids]


def continuous_quaternions(q: ArrayLike) -> FloatArray:
    q = np.array(q, dtype=float, copy=True)
    norms = np.linalg.norm(q, axis=1)
    if np.any(norms < 1e-12) or not np.isfinite(q).all():
        raise ValueError("Invalid quaternion")
    q /= norms[:, None]
    for i in range(1, len(q)):
        if np.dot(q[i - 1], q[i]) < 0:
            q[i] *= -1
    return q


def velocities(model: mujoco.MjModel, qpos: FloatArray, fps: float) -> FloatArray:
    out = np.empty((len(qpos), model.nv))
    for i in range(len(qpos) - 1):
        mujoco.mj_differentiatePos(model, out[i], 1 / fps, qpos[i], qpos[i + 1])
    out[-1] = out[-2]
    return out


def validate_arrays(
    model: mujoco.MjModel, qpos: FloatArray, qvel: FloatArray, timestamps: FloatArray
) -> None:
    if qpos.ndim != 2 or qpos.shape[1] != model.nq or len(qpos) < 2:
        raise ValueError("Invalid qpos dimensions")
    if qvel.shape != (len(qpos), model.nv):
        raise ValueError("Invalid qvel dimensions")
    if timestamps.shape != (len(qpos),) or np.any(np.diff(timestamps) <= 0):
        raise ValueError("Timestamps must be strictly increasing")
    if timestamps[0] != 0 or timestamps[-1] <= 0:
        raise ValueError("Trajectory must start at zero and have positive duration")
    if not all(np.isfinite(a).all() for a in (qpos, qvel, timestamps)):
        raise ValueError("Non-finite trajectory")
    if not np.allclose(np.linalg.norm(qpos[:, 3:7], axis=1), 1, atol=1e-6):
        raise ValueError("Root quaternions must be normalized")
    ids, qa, _ = joint_layout(model)
    limited = model.jnt_limited[ids].astype(bool)
    bounds = model.jnt_range[ids][limited]
    if np.any(qpos[:, qa[limited]] < bounds[:, 0] - 1e-6) or np.any(
        qpos[:, qa[limited]] > bounds[:, 1] + 1e-6
    ):
        raise ValueError("Trajectory violates joint limits")


def model_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Playback:
    """Single-threaded engine; callers serialize access, including rendering."""

    def __init__(self, assets: AssetStore, clip: str = "original") -> None:
        self.assets, self.clip = assets, clip
        self.model = load_model(assets.model_path)
        self.data = mujoco.MjData(self.model)
        path = assets.clip_path(clip)
        with np.load(path, allow_pickle=False) as arrays:
            self.qpos = cast(FloatArray, arrays["qpos"])
            self.qvel = cast(FloatArray, arrays["qvel"])
            self.timestamps = cast(FloatArray, arrays["timestamps"])
            self.metadata = cast(MotionMetadata, json.loads(str(arrays["metadata"])))
        validate_arrays(self.model, self.qpos, self.qvel, self.timestamps)
        if self.metadata["model_sha256"] != model_hash(assets.model_path):
            raise ValueError("Trajectory was retargeted to a different model")
        fps = self.metadata["fps"]
        if (
            not np.isfinite(fps)
            or fps <= 0
            or not np.allclose(np.diff(self.timestamps), 1 / fps)
        ):
            raise ValueError("Clip cadence does not match its metadata")
        self.duration = float(self.timestamps[-1])
        self.playing = False
        self.time = 0.0
        self.reset()

    def seek(self, seconds: float) -> None:
        if not np.isfinite(seconds):
            raise ValueError("Time must be finite")
        self.time = float(np.clip(seconds, 0, self.duration))
        i = min(
            int(np.searchsorted(self.timestamps, self.time, side="right")) - 1,
            len(self.timestamps) - 2,
        )
        i = max(i, 0)
        dt = self.timestamps[i + 1] - self.timestamps[i]
        fraction = (self.time - self.timestamps[i]) / dt
        tangent = np.empty(self.model.nv)
        mujoco.mj_differentiatePos(
            self.model, tangent, float(dt), self.qpos[i], self.qpos[i + 1]
        )
        self.data.qpos[:] = self.qpos[i]
        mujoco.mj_integratePos(
            self.model, self.data.qpos, tangent, float(fraction * dt)
        )
        self.data.qvel[:] = (1 - fraction) * self.qvel[i] + fraction * self.qvel[i + 1]
        self.data.time = self.time
        mujoco.mj_forward(self.model, self.data)

    def reset(self) -> None:
        self.playing = False
        mujoco.mj_resetData(self.model, self.data)
        self.seek(0)

    def play(self) -> None:
        if self.time >= self.duration:
            self.seek(0)
        self.playing = True

    def pause(self) -> None:
        self.playing = False

    def stop(self) -> None:
        self.reset()

    def advance(self, dt: float) -> None:
        if not np.isfinite(dt) or dt < 0:
            raise ValueError("Advance requires finite nonnegative dt")
        if self.playing:
            self.seek(self.time + dt)
            if self.time >= self.duration:
                self.playing = False

    def status(self) -> PlaybackStatus:
        return {
            "mode": "kinematic_reference_replay",
            "time": self.time,
            "duration": self.duration,
            "playing": self.playing,
        }
