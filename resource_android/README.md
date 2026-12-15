# resource_android

Android emulator layer, loaded on top of `resource/` by the `nikki_android` controller (`attach_resource_path`) and,
for the agent's own lookups, by `agent/android/paths.py` (`resource_layers`). It holds only what differs on the phone
layout: pipeline nodes with other regions or templates, phone images under `image/` with the same relative names as
the PC images they replace, and catalog entries in `image/game/catalog.json` (merged field by field over the base
catalog). See `docs/android-support-plan.md`, decisions 3 and 4, and `docs/android-on-upstream-design.md`.

The Android task entries are in `pipeline/android_entries.json`: eight public `MaaNikki_Android_*` entries, each one
`Custom` node calling its `nikki.android.*` action with empty `next` and `on_error`. The runner's dev-only entries
(`MaaNikki_AndroidWalkProbe`, `MaaNikki_AndroidCrystalRoute`, `MaaNikki_AndroidPhotoShot`) are in their own files. Every other node only
recognises (`DoNothing`); `scripts/test_android_resources.py` checks all of this. The Windows package does not include
this directory.
