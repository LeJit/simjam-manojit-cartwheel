# Choreorobotics: Cartwheel → Unitree G1

**Local review build: no registry module/assets have been published yet.**

Human motion captured/authored with Cartwheel is retargeted onto a Unitree G1 and
replayed in MuJoCo. A live RGB camera shows the robot, and a repeatable test service
selects and runs either prepared choreography clip.

This is **kinematic reference replay, not dynamically validated robot control**.
A passing run means the finite, joint-limited reference completed playback—not
that a physical G1 could balance or execute the motion.

- Simulator: MuJoCo on an Apple Silicon Mac.
- Proposed module: `hackathons:simjam-manojit-cartwheel`.
- Team: Manojit Nandi.
- Source: https://github.com/LeJit/simjam-manojit-cartwheel
- Recording: capture from `scene-cam`; no public recording is included yet.

## Local review setup
Tested tools: Pixi 0.81.0 and `viam-server` v1.11.2 on macOS arm64.
Only `darwin/arm64` is enabled; Linux and Intel Macs are not claimed as supported.

From this checkout:
```sh
./setup.sh
pixi run --locked prepare-assets --source-project /path/to/viam_cartwheel
pixi run --locked check
./build.sh
pixi run --locked check-package
pixi run --locked test-package
```

`setup.sh` installs the locked Pixi environment without sudo/system changes.
The source project is needed **only to stage the already-prepared, approved
trajectories and verified G1 assets**. It is not needed by the packaged executable.
No Cartwheel account/key, Blender, API calls or new generation jobs are needed
to run either prepared clip.

Local review artifacts:
- `dist/archive.tar.gz`: module executable, manifest, README and license notices.
- `dist/simjam-assets-0.0.1.tar.gz`: separate checked asset package with both clips.
- SHA-256 files alongside the archives.
- `.local/assets/`: unpacked local asset staging.
- `.local/verification/`: results and actual camera images from package tests.

Reviewers receiving these artifacts can unpack the asset archive into a local
directory and use it as `asset_root`; private development sources are unnecessary.
Do not publish `build/`, `.local/`, secrets, raw capture media or generated source
animation files.

## Start the local review machine
```sh
pixi run --locked config
viam-server -config .local/machine.json -disable-mdns -ftdc=false
```

The generated config points at this checkout's built executable and staged
assets, and binds only to `127.0.0.1:8093`. It is local and unauthenticated.
Use a different `config --port` if necessary. Stop it with Ctrl-C in its terminal.
Do not replace a currently linked machine's config with this local test config.

The three resources are:
- `sim-world`: owns MuJoCo reference state, assets and playback.
- `scene-cam`: 640×480 RGB images; set refresh to **Live**.
- `simjam-test`: generic test service with the commands below.

## Run the task
Send to the `simjam-test` service's DoCommand box:

| Command | Result |
| --- | --- |
| `{"command":"reset"}` | Returns to the selected clip's first frame; `{"reset":true}`. |
| `{"command":"run"}` | Runs the selected clip once and returns `passed`, `summary`, `metrics`. |
| `{"command":"status"}` | Last run result. |
| `{"command":"list_clips"}` | Available public clip IDs and numeric metadata. |
| `{"command":"select_clip","clip":"failed-front-flip"}` | Selects the other clip, paused at its first frame. |
| `{"command":"run","clip":"original"}` | Selects and runs a specific clip once. |

Clips:
- `original`: 233 frames, 30 fps, 7.73 s.
- `failed-front-flip`: 142 frames, 30 fps, 4.70 s.

On startup `original` is selected and paused. A run validates reference arrays
and completes one pass. Metrics include frame count, duration and recorded
landmark fit error. Every result declares `physics_validated: false`.
Reset, selection and seek during an active test must not be reported as success.

For a continuous visual demo, send to **`sim-world`**:
```json
{"command":"play","loop":true}
```

`pause` disables looping and holds the pose. `stop`/`reset` disable it and return
to the beginning. `seek` accepts numeric `seconds`. Loops jump from final to first
pose without blending. Keep the camera visible in Quick Test or a popped-out card.

## Assets and privacy
The asset-preparation tool uses an explicit allowlist. It verifies the G1 files
against the development project's trusted upstream lock, copies their BSD notice,
and strips the prepared NPZ files down to qpos/qvel/timestamps and public numeric
metadata. SHA-256 integrity is checked at runtime.

The bundle does **not** contain source-human skeleton arrays, raw videos,
FBX/Blender scenes, job records, signed URLs, API keys or the original repository.
The user authorized sharing the prepared G1 trajectories and required G1 assets.
The G1 model is from MuJoCo Menagerie at the revision recorded in the asset
manifest; its BSD-3-Clause text is retained at `g1/LICENSE`.

The camera is the supported viewing path. This custom whole-body runtime is not
the stock `viam-labs:mujoco-sim` arm/world implementation, and does not provide
native 3D-scene motion planning or a physics-tracking controller.

## What can go wrong
- **Missing asset manifest/checksum mismatch:** point `asset_root` at the prepared
  package root, not its `g1/` subdirectory; do not bypass checksum checks.
- **Frozen camera:** select Live refresh and send play/run. New modules start paused.
- **Unknown clip:** use `list_clips`; do not pass filesystem paths as clip names.
- **Graphics/import error:** this package is tested on Apple Silicon macOS only;
  report the error rather than treating it as a passed simulation.
- **Incomplete run:** reset/seek/clip changes interrupt it. Run again after review.

`test-package` starts its own temporary, loopback-only server with isolated
VIAM_HOME and relocated executable/assets, runs both clips, captures images and
shuts down only that test server. It does not touch the existing demo or cloud.

## Registry release and official submission
[`machine-configs/mujoco.json`](machine-configs/mujoco.json) is a **pending-release
template**, not a currently published configuration. Its organization/package
placeholder must be replaced only after the reviewed asset upload succeeds.
Module/package version 0.0.1 is proposed, not claimed as released.

See [RELEASE.md](RELEASE.md) for the approval-gated upload/publish/push/deploy steps.
No registry writes or Git pushes are performed by setup, build or tests.

## License
Source code is Apache-2.0; see [LICENSE](LICENSE) and [NOTICE](NOTICE).
Model assets retain their own BSD-3-Clause license. Collected dependency license
notices accompany the module archive. Confirm the notices and distribution
permissions during release review.
