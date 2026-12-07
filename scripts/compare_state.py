#!/usr/bin/env python3
"""Compare the intended configuration (rendered from Git) with the running state.

The running state stands in for what Panorama would return for the device.
Keys that start with "_" (for example _runtime) are operational data and are
never compared.

Desired presence follows the device status:
  in-service      -> the device must exist with exactly the intended values
  planned         -> the device must not exist yet (IP and name reserved only)
  decommissioned  -> the device must not exist any more

Output (JSON on stdout):
  in_sync        true when nothing would change
  change_types   any of: provision, upgrade, config, decommission
  changes        list of {path, action, running, intended}
  runtime        the running device's _runtime block (for pre-checks)

Usage: compare_state.py <intended.yml> <running.yml>   (running file may be missing)
"""
from __future__ import annotations

import json
import os
import sys

import yaml

MISSING = object()


def load(path):
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def strip_runtime(data):
    if isinstance(data, dict):
        return {k: strip_runtime(v) for k, v in data.items() if not str(k).startswith("_")}
    return data


def flatten(data, prefix=""):
    flat = {}
    if isinstance(data, dict) and data:
        for key, value in data.items():
            flat.update(flatten(value, f"{prefix}.{key}" if prefix else str(key)))
    else:
        flat[prefix] = data
    return flat


def jsonable(value):
    return None if value is MISSING else value


def compare(intended: dict, running: dict | None) -> dict:
    present = intended.get("status") == "in-service"
    runtime = (running or {}).get("_runtime", {})

    if not present:
        if running is None:
            return {"in_sync": True, "change_types": [], "changes": [], "runtime": runtime}
        return {
            "in_sync": False,
            "change_types": ["decommission"],
            "changes": [{"path": "(device)", "action": "remove", "running": "present", "intended": "absent"}],
            "runtime": runtime,
        }

    want = flatten(strip_runtime(intended))
    have = flatten(strip_runtime(running)) if running is not None else {}
    changes = []
    for path in sorted(set(want) | set(have)):
        w, h = want.get(path, MISSING), have.get(path, MISSING)
        if w != h:
            action = "add" if h is MISSING else "remove" if w is MISSING else "change"
            changes.append({"path": path, "action": action, "running": jsonable(h), "intended": jsonable(w)})

    if running is None:
        types = ["provision"]
    else:
        types = []
        if any(c["path"].startswith("software.") for c in changes):
            types.append("upgrade")
        if any(not c["path"].startswith("software.") for c in changes):
            types.append("config")
    return {"in_sync": not changes, "change_types": types, "changes": changes, "runtime": runtime}


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    intended = load(sys.argv[1])
    if intended is None:
        print(f"intended file {sys.argv[1]} not found", file=sys.stderr)
        return 2
    print(json.dumps(compare(intended, load(sys.argv[2]))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
