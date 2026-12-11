# Release checklist — pending user review

Nothing in this local preparation registers or publishes a module, uploads
assets, pushes Git commits, creates a submission issue or changes a live machine.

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
viam module create --name simjam-manojit-cartwheel --public-namespace hackathons
viam module update
viam module upload --version 0.0.1 --platform darwin/arm64 --upload dist/archive.tar.gz
```

Check the installed CLI's help before execution. Skip registration if the module
already exists with the intended owner; never overwrite another team's module.
The local manifest's visibility is public, but no remote registry object has
been created by this work.

Upload `dist/simjam-assets-0.0.1.tar.gz` as a versioned `archive` package through
the approved Viam package upload flow. Use the returned real package identifier
to replace `REPLACE_WITH_ORG_ID` in the machine config. The package-root reference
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
