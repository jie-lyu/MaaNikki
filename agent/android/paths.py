"""Where an Android run reads resources and writes data (docs/android-on-upstream-design.md 3.2; replaces the old
stack's app_paths for the Android package).

- The data root is upstream's ``client_config.data_dir``: on macOS the directory the client passes in
  ``MAANIKKI_DATA_DIR`` (~/Library/Application Support/MXU). The layout below it is unchanged (android.device names
  every relative path). Device input needs a data directory the client (or the runner) chose: ``chosen_data_root``
  is None without ``MAANIKKI_DATA_DIR``, never the install directory a bare run would fall back to.
- Resources: the install directory's ``resource/``, with ``resource_android/`` over it (the Android controller's
  ``attach_resource_path``); Android code looking for an image looks in ``resource_android/`` first.
"""
from __future__ import annotations

import os
from pathlib import Path

from client_config import data_dir

ROOT = Path(__file__).resolve().parents[2]  # the install directory (agent/, resource/, resource_android/, ...)
RESOURCE_ROOT = ROOT
DATA_DIR_ENV = "MAANIKKI_DATA_DIR"
ANDROID_RESOURCE_DIR = "resource_android"
DATA_ROOT = data_dir(ROOT)


def data_root() -> Path:
    """The data root now (upstream's client_config.data_dir; the install directory without the client's variable)."""
    return data_dir(ROOT)


def chosen_data_root() -> Path | None:
    """The data directory the client or the runner gave this process (MAANIKKI_DATA_DIR), or None."""
    if not os.environ.get(DATA_DIR_ENV, "").strip():
        return None
    return data_dir(ROOT)


def resource_layers(base: Path | None = None) -> tuple[Path, ...]:
    """The resource directories an Android run loads, base first: resource/, then resource_android/ over it."""
    base = Path(base) if base is not None else RESOURCE_ROOT / "resource"
    return (base, base.parent / ANDROID_RESOURCE_DIR)


def resolve_resource_image(relative, base: Path | None = None) -> Path | None:
    """The image file for ``relative`` (a path under image/): resource_android/'s when it holds one inside its own
    image/ directory, else resource/'s path exactly (existing or not). None when that path leaves image/. An
    overriding file that is missing or leaves its image/ directory is skipped, never a veto."""
    layers = resource_layers(base)
    for layer in reversed(layers[1:]):
        root = (layer / "image").resolve()
        path = (root / relative).resolve()
        if path.is_relative_to(root) and path.is_file():
            return path
    root = (layers[0] / "image").resolve()
    path = (root / relative).resolve()
    return path if path.is_relative_to(root) else None


def android_output_dir(*parts) -> Path:
    """Where an Android run writes its framework log, message log and failure scenes: <data root>/logs/android/...
    (android.device.ANDROID_OUTPUT_DIR), outside the debug/ tree the desktop client's diagnostic collector scans."""
    from android.device import ANDROID_OUTPUT_DIR
    return data_root().joinpath(*ANDROID_OUTPUT_DIR, *parts)
