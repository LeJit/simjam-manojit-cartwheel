# Choreorobotics: Cartwheel → Unitree G1

**Viam module `0.0.2` for `darwin/arm64`; asset package `0.0.1`.**

Human motion captured/authored with Cartwheel is retargeted onto a Unitree G1 and
replayed in MuJoCo. A live RGB camera and simulated pelvis IMU expose the motion;
a test service runs either prepared clip and can check a declared rotation goal.

This is **kinematic reference replay, not dynamically validated robot control**.
Neither a completed replay nor a rotation test proves balance or a safe landing.
All results retain `physics_validated: false`.

- Module: [hackathons:simjam-manojit-cartwheel](https://app.viam.com/module/hackathons/simjam-manojit-cartwheel)
- Source: https://github.com/LeJit/simjam-manojit-cartwheel
- Team: Manojit Nandi
- Simulator/platform: MuJoCo on Apple Silicon macOS; no Linux/Intel support claimed.
- Submission machine: `manojit-cartwheel`, in `hackathons / Sim Jam`.

## Run the registry-backed simulation
1. Create/select an authorized Viam machine in the hackathons organization.
2. Copy [machine-configs/mujoco.json](machine-configs/mujoco.json) into its saved
   resource configuration, merging rather than deleting unrelated resources.
3. Start `viam-server` with that machine's private startup configuration.
4. Wait for the module and asset downloads and ready resources, normally within
   a few minutes on the first start.
5. Open `scene-cam` and set its refresh dropdown to **Live**. Keep it visible in
   Quick Test or a popped-out panel while sending test commands.

The JSON pins module version `0.0.2` and archive package `0.0.1`; it contains no
credentials or developer checkout paths. The package root is resolved from
`${packages.archive.simjam-assets}`. The runtime does not need Blender, a Python
environment, the development checkout or Cartwheel credentials.

The standalone JSON names its world `sim-world`. On the existing submission
machine, the replay world is **`g1-world`** to preserve a separately configured
stock `sim-world`; its camera, IMU and test service point to `g1-world`.

Resources:
- `sim-world` / deployed `g1-world`: replay controls and state.
- `scene-cam`: 640×480 RGB images.
- `pelvis-imu`: orientation and angular velocity from the replayed pelvis body.
- `simjam-test`: reset/run/status, clip selection and rotation testing.

## Run the task
Send to the **`simjam-test` generic service**:

| Command | Result |
| --- | --- |
| `{"command":"reset"}` | Stops playback and returns to the selected clip's start; `{"reset":true}`. |
| `{"command":"run"}` | Plays the selected clip once; `passed` means valid replay completed. |
| `{"command":"status"}` | Last run result, including metrics. |
| `{"command":"list_clips"}` | Available IDs and public numeric metadata. |
| `{"command":"select_clip","clip":"failed-front-flip"}` | Selects that clip, paused at its first frame. |
| `{"command":"run","clip":"original"}` | Selects and replays a specific clip. |
| `{"command":"test_rotation","clip":"failed-front-flip","rotation_axis":"pitch"}` | Plays once; `passed` means the declared rotation criterion was met. |

Prepared clips:
- `original`: 233 frames, 30 fps, 7.73 s.
- `failed-front-flip`: 142 frames, 30 fps, 4.70 s.

Ordinary `run` preserves the replay-completion meaning of `passed`, while also
returning `rotation_verified` and `metrics.rotation`. `test_rotation` gates
`passed` on the rotation criterion instead. The result's `test_kind` distinguishes
these cases. A reset, seek or clip change during a test interrupts it.

For a continuous demo, send to the replay **world component**:
```json
{"command":"play","loop":true}
```
Pause disables looping and holds the pose; stop/reset return to the beginning.
Seek accepts numeric seconds. Loop boundaries jump without transition blending.
Newly started modules begin paused.

## Pelvis movement sensor
`pelvis-imu` implements `rdk:component:movement_sensor`:
- `GetOrientation`: pelvis world orientation, converted through the SDK to Viam's
  orientation-vector representation with theta in degrees.
- `GetAngularVelocity`: pelvis-local X/Y/Z rotation rate in **degrees/second**.
- `GetReadings`: world quaternion in wxyz order, angular velocity, replay time,
  coordinate-frame labels and `sample_source: kinematic_replay`.
- `GetProperties`: advertises only orientation and angular velocity.

GPS, compass, linear acceleration/velocity and hardware accuracy are unsupported,
not fabricated as zero. These readings come from prescribed MuJoCo replay state,
not an independent hardware measurement.

## Rotation test definition
Every run audits **all reference frames reached**, using separate MuJoCo body
state. Skipping camera or RPC polls cannot skip audit frames.

The default axis is pitch. `rotation_axis` can be roll, pitch or yaw, expressed in
the **initial pelvis coordinate frame**. The criterion is signed angular excursion
of at least 330°: a 360° target with a declared 30° tolerance. Roll/pitch also
require an inverted pose of at least 120° tilt. Yaw turns do not require inversion.

The monitor integrates short quaternion increments, not absolute back-and-forth
travel or just matching endpoints. Steps of 175° or more make sampling unreliable
and fail verification. A fixed-axis test may fail a complex multi-axis routine;
thresholds are not lowered just to force stored clips to pass.

Metrics include net rotation, excursion, maximum/final tilt, sample count,
sampling validity and final angular speed. `final_upright` is only a posture
proxy (tilt ≤15°), not foot support or landing stability.
`landing_validated` and `physics_validated` remain false even when rotation passes.
Completing a turn and landing safely are deliberately different results.

## Local development and package verification
Tested tools: Pixi 0.81.0 and Viam server v1.11.2.
```sh
./setup.sh
pixi run --locked check
./build.sh
pixi run --locked check-package
pixi run --locked test-package
```

The existing asset bundle can be downloaded with the Viam CLI:
```sh
viam packages export --org-id 6d6c7293-bc67-43e4-9c8b-31c76aac27d3 --name simjam-manojit-cartwheel-assets --version 0.0.1 --type archive --destination .local/downloads
```
For development, unpack the verified bundle into `.local/assets/`; its root must
contain `manifest.json`. Alternatively, authorized developers can regenerate the
same sanitized bundle from the private preprocessing project:
```sh
pixi run --locked prepare-assets --source-project /path/to/viam_cartwheel
```

`test-package` relocates the built executable/assets, starts its own temporary
loopback-only server with isolated VIAM_HOME, exercises both clips, sensor RPCs,
rotation results, real camera scene changes and looping, and stops only its
server. It never changes the linked machine. Evidence is in `.local/verification/`.

To leave a separate local review demo at `http://127.0.0.1:8093`:
```sh
pixi run --locked config
viam-server -config .local/machine.json -disable-mdns -ftdc=false
```
It is unauthenticated but loopback-only. Stop it with Ctrl-C.

## Assets, privacy and limitations
Only verified G1 model files/notices and sanitized G1 replay arrays are packaged.
No raw video, FBX/Blender source, source-human skeleton arrays, private job records,
signed URLs or credentials are included. Asset and clip hashes are verified.
The G1 BSD-3-Clause license is retained at `g1/LICENSE` in the asset package.

The custom whole-body runtime is not the stock mujoco-sim world/arm model. Camera
viewing is supported; native 3D-scene motion planning and dynamics tracking are not.
The user authorized distribution of these prepared trajectories and required G1
assets. No new Cartwheel generation is needed to replay them.

Troubleshooting:
- Missing manifest/checksum error: point `asset_root` at the package root, not `g1/`.
- Frozen camera: choose Live refresh and send play/run.
- Unknown clip: use list_clips; clip IDs are not filesystem paths.
- A rotation failure can be a valid measurement, not a software failure; inspect
  its axis, excursion and inversion metrics.
- A passing rotation with `final_upright: false` is not a successful landing.

## Release
Module source is Apache-2.0; see [LICENSE](LICENSE) and [NOTICE](NOTICE). Dependency
notices are included in the module archive; G1 assets retain BSD-3-Clause.
See [RELEASE.md](RELEASE.md) for versioned upload and deployment steps. Build/test
commands do not upload, push code, create keys or alter a live machine.
