from typing import Literal, TypedDict

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]
IndexArray = NDArray[np.int32] | NDArray[np.int64]


class MotionMetadata(TypedDict):
    fps: float
    model_sha256: str
    landmark_rmse_m: float
    clip_label: str
    schema_version: int


class PlaybackStatus(TypedDict):
    mode: Literal["kinematic_reference_replay"]
    time: float
    duration: float
    playing: bool
