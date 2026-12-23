"""Which agent a run gets: the Android emulator agent (agent/android) or upstream's desktop agent.

agent/main.py asks once, before any other import, so that an Android run never loads a desktop module.
Two separate conditions, both required:

- ``controller_is_adb``: the controller the client submitted for this run (``PI_CONTROLLER``) is an Adb
  controller. The client's saved configuration is never consulted: without a submitted Adb controller the run is a
  desktop run, exactly as before.
- ``host_supported``: this host is one the Android agent has been verified on. macOS only for now; a Windows host
  is added here (and nowhere else in the agent) once it has been tested.

Standard library only: this module is imported by every agent start, desktop runs included.
"""
from __future__ import annotations

import json
import os
import sys

SUPPORTED_HOSTS = frozenset({"darwin"})


def submitted_controller_type(environ=None):
    """The ``type`` of the submitted controller definition, or None when absent or not a JSON object."""
    raw = (os.environ if environ is None else environ).get("PI_CONTROLLER")
    if not isinstance(raw, str):
        return None
    try:
        controller = json.loads(raw)
    except (TypeError, ValueError, RecursionError):  # deeply nested input raises RecursionError
        return None
    if not isinstance(controller, dict):
        return None
    value = controller.get("type")
    return value if isinstance(value, str) else None


def controller_is_adb(environ=None) -> bool:
    return submitted_controller_type(environ) == "Adb"


def host_supported(platform=None) -> bool:
    return (sys.platform if platform is None else platform) in SUPPORTED_HOSTS


def android_target(environ=None, platform=None) -> bool:
    """True when this agent process is an Android emulator run. The host is checked first: on an unsupported host
    the submitted controller is not even parsed."""
    return host_supported(platform) and controller_is_adb(environ)
