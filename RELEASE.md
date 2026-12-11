# Release checklist — v0.0.2

Version 0.0.1 was published and deployed. The sensor/rotation update uses module
version 0.0.2 and reuses asset package 0.0.1. Release and deployment require user
authorization; setup/build/tests themselves perform no external writes.

## Review before public release
1. Inspect source changes, README, meta.json and both archive inventories.
2. Verify `pixi run --locked check`, `check-package` and `test-package`.
3. Review `.local/verification/results.json` and the camera images for both clips.
4. Confirm Apache-2.0 source licensing, dependency notices, G1 BSD notices and the
   approved prepared-motion distribution scope. Raw videos and capture/source
   assets must remain excluded.
5. Approve the code push, asset upload, module registration/release and a specific
   target machine deployment. These are distinct external changes.

## After approval
Install the Viam CLI, then use `viam whoami` / `viam login` to authorize it.
MCP authorization does not automatically authenticate the CLI. Do not create
new API keys automatically or place them in this public repository.

Confirm module name availability, organization permissions and unused version
numbers before running the following proposed commands from the checkout:
```sh
viam module update
viam module upload --version 0.0.2 --platform darwin/arm64 --upload dist/archive.tar.gz
```

Check the installed CLI's help before execution. Skip registration if the module
already exists with the intended owner; never overwrite another team's module.
The registry object already exists; do not recreate it or overwrite a used version.

Reuse the existing `6d6c7293-bc67-43e4-9c8b-31c76aac27d3/simjam-manojit-cartwheel-assets`
archive version 0.0.1; do not upload another copy. The package-root reference
is `${packages.archive.simjam-assets}`; Viam resolves this to the downloaded root.
Pin both module and package versions, not latest.

Push the reviewed source to the user's fork with required commit attribution.
Do not push build output, asset archives, .local state, credentials or raw media.
Before deploying, back up the target's current saved config and revision. Merge
the reviewed resources without deleting unrelated modules or fragment imports.

Verify ready resources, actual camera frames and reset/run/status for both clips
on the published module. Only then use the competition's issue template at
https://github.com/viamrobotics/sim-jam/issues/new?template=submission.yml after
separate authorization. Keep the judges' machine online for judging.

## Platform boundary
Only darwin/arm64 is prepared and locally verified. Do not advertise Linux or
enable a Linux cloud build until its native dependencies and rendering have been
tested. The packaged runtime needs neither Blender nor Cartwheel credentials.
