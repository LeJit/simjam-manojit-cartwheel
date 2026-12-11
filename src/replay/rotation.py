"""Rotation evidence from sampled pelvis state; not a dynamics/landing test."""

import math
from typing import Any

import mujoco
import numpy as np

from replay.types import FloatArray

AXES = {"roll": 0, "pitch": 1, "yaw": 2}


def multiply(a: FloatArray, b: FloatArray) -> FloatArray:
    return np.r_[
        a[0] * b[0] - a[1:] @ b[1:],
        a[0] * b[1:] + b[0] * a[1:] + np.cross(a[1:], b[1:]),
    ]


class RotationMonitor:
    """Integrate short signed rotation increments in the initial-pelvis frame.

    Excursion, not absolute traveled angle, prevents repeated partial forward/
    backward rocking from being counted as a complete turn.
    """

    def __init__(self, axis: str = "pitch") -> None:
        if axis not in AXES:
            raise ValueError("rotation_axis must be roll, pitch or yaw")
        self.axis = axis
        self.previous: FloatArray | None = None
        self.basis = np.eye(3)
        self.cumulative = np.zeros(3)
        self.low = self.high = 0.0
        self.max_step = self.max_tilt = self.final_tilt = 0.0
        self.final_angular_speed = 0.0
        self.samples = 0
        self.last_time = -1.0
        self.sampling_valid = True

    def observe(
        self, quat: FloatArray, seconds: float, angular_speed_rad_s: float = 0.0
    ) -> None:
        q = np.array(quat, dtype=float, copy=True)
        if q.shape != (4,) or not np.isfinite(q).all() or np.linalg.norm(q) < 1e-12:
            raise ValueError("Invalid pelvis quaternion")
        if not math.isfinite(seconds) or seconds <= self.last_time:
            raise ValueError("Rotation samples need strictly increasing timestamps")
        if not math.isfinite(angular_speed_rad_s) or angular_speed_rad_s < 0:
            raise ValueError("Angular speed must be finite and nonnegative")
        q /= np.linalg.norm(q)
        matrix = np.zeros(9)
        mujoco.mju_quat2Mat(matrix, q)
        rotation = matrix.reshape(3, 3)
        self.final_tilt = math.degrees(math.acos(float(np.clip(rotation[2, 2], -1, 1))))
        self.max_tilt = max(self.max_tilt, self.final_tilt)
        self.final_angular_speed = math.degrees(angular_speed_rad_s)
        if self.previous is None:
            self.basis = rotation.copy()
        else:
            if np.dot(q, self.previous) < 0:
                q *= -1
            delta = multiply(q, self.previous * np.array([1.0, -1.0, -1.0, -1.0]))
            length = float(np.linalg.norm(delta[1:]))
            angle = 2 * math.atan2(length, max(0.0, float(delta[0])))
            self.max_step = max(self.max_step, math.degrees(angle))
            if math.degrees(angle) >= 175:
                self.sampling_valid = False
            vector = delta[1:] * angle / length if length > 1e-12 else np.zeros(3)
            self.cumulative += self.basis.T @ vector
            signed = math.degrees(float(self.cumulative[AXES[self.axis]]))
            self.low, self.high = min(self.low, signed), max(self.high, signed)
        self.previous = q
        self.last_time = seconds
        self.samples += 1

    def report(self) -> dict[str, Any]:
        excursion = self.high - self.low
        inverted = self.max_tilt >= 120
        passed = (
            self.samples >= 2
            and self.sampling_valid
            and excursion >= 330
            and (self.axis == "yaw" or inverted)
        )
        return {
            "passed": passed,
            "axis": self.axis,
            "axis_frame": "initial_pelvis",
            "target_degrees": 360.0,
            "tolerance_degrees": 30.0,
            "threshold_degrees": 330.0,
            "axis_excursion_degrees": excursion,
            "signed_net_degrees": math.degrees(float(self.cumulative[AXES[self.axis]])),
            "max_tilt_degrees": self.max_tilt,
            "final_tilt_degrees": self.final_tilt,
            "inverted_seen": inverted,
            "final_upright": self.final_tilt <= 15,
            "final_angular_speed_deg_s": self.final_angular_speed,
            "sample_count": self.samples,
            "max_sample_rotation_degrees": self.max_step,
            "sampling_valid": self.sampling_valid,
            "sample_source": "mujoco_pelvis_from_kinematic_reference_frames",
            "landing_validated": False,
            "physics_validated": False,
        }
