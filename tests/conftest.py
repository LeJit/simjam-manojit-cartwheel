import json
from pathlib import Path

import mujoco
import numpy as np
import pytest

from replay.assets import AssetStore, sha256

XML = """<mujoco><compiler angle="radian"/><option/><asset/><worldbody>
<body name="pelvis" pos="0 0 1"><freejoint/><geom size=".1"/><body>
<joint name="joint" range="-1 1" limited="true"/><geom size=".05"/>
</body></body></worldbody></mujoco>"""


@pytest.fixture
def assets(tmp_path: Path) -> AssetStore:
    (tmp_path / "g1").mkdir()
    model_path = tmp_path / "g1/g1.xml"
    model_path.write_text(XML)
    model = mujoco.MjModel.from_xml_string(XML)
    hashes = {"g1/g1.xml": sha256(model_path)}
    clips = {}
    for name in ("original", "failed-front-flip"):
        path = tmp_path / f"{name}.npz"
        qpos = np.tile(model.qpos0, (3, 1))
        qpos[:, -1] = [0.0, 0.1, 0.2]
        np.savez_compressed(
            path,
            qpos=qpos,
            qvel=np.zeros((3, model.nv)),
            timestamps=np.array([0.0, 0.05, 0.1]),
            metadata=json.dumps(
                {
                    "schema_version": 1,
                    "model_sha256": hashes["g1/g1.xml"],
                    "fps": 20.0,
                    "clip_label": name,
                    "landmark_rmse_m": 0.01,
                }
            ),
        )
        hashes[path.name] = sha256(path)
        clips[name] = {
            "path": path.name,
            "frames": 3,
            "duration_seconds": 0.1,
            "label": name,
        }
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "model": "g1/g1.xml",
                "clips": clips,
                "sha256": hashes,
            }
        )
    )
    return AssetStore(tmp_path)
