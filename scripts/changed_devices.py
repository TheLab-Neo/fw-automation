#!/usr/bin/env python3
"""Work out which firewalls a change touches, from the Git diff.

Scope rules
  regions/<r>/sites/<s>/devices/<host>.yml  added/modified -> that host
  regions/<r>/sites/<s>/site.yml            modified       -> every device in that site
  regions/<r>/region.yml                    modified       -> every device in that region
  global/settings.yml                       modified       -> every device
  anything else (docs, software standard)                  -> no device
  a deleted or renamed device file is refused: set "status: decommissioned" instead

Usage: changed_devices.py --repo <path> --base <sha> --head <sha> [--github-output]
Prints JSON; with --github-output also writes hosts=, count=, has_changes= to $GITHUB_OUTPUT.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fwlib import load_repo  # noqa: E402


def git_diff(repo: str, base: str, head: str) -> list[tuple[str, str]]:
    out = subprocess.run(
        ["git", "-C", repo, "diff", "--name-status", "--no-renames", f"{base}...{head}"],
        check=True, capture_output=True, text=True,
    ).stdout
    rows = []
    for line in out.splitlines():
        status, _, path = line.partition("\t")
        rows.append((status.strip(), path.strip()))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", required=True)
    ap.add_argument("--github-output", action="store_true")
    args = ap.parse_args()

    repo = load_repo(args.repo)
    hosts: set[str] = set()
    reasons: list[str] = []
    errors: list[str] = []

    for status, path in git_diff(args.repo, args.base, args.head):
        parts = Path(path).parts
        if parts[:1] == ("regions",) and len(parts) == 6 and parts[4] == "devices":
            host = Path(path).stem
            if status.startswith("D"):
                errors.append(f"{path}: deleting a device record is not allowed; set 'status: decommissioned'")
                continue
            hosts.add(host)
            reasons.append(f"{host}: device record {'added' if status.startswith('A') else 'changed'}")
        elif parts[:1] == ("regions",) and len(parts) == 5 and parts[4] == "site.yml":
            region, site = parts[1], parts[3]
            members = [d.hostname for d in repo.regions[region].sites[site].devices]
            hosts.update(members)
            reasons.append(f"site {region}/{site} changed: {', '.join(members) or 'no devices'}")
        elif parts[:1] == ("regions",) and len(parts) == 3 and parts[2] == "region.yml":
            region = parts[1]
            members = [d.hostname for s in repo.regions[region].sites.values() for d in s.devices]
            hosts.update(members)
            reasons.append(f"region {region} changed: {', '.join(members) or 'no devices'}")
        elif path == "global/settings.yml":
            members = [d.hostname for d in repo.devices()]
            hosts.update(members)
            reasons.append("global settings changed: all devices")

    result = {"hosts": sorted(hosts), "count": len(hosts), "reasons": reasons, "errors": errors}
    print(json.dumps(result, indent=2))

    if args.github_output and os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write(f"hosts={','.join(result['hosts'])}\n")
            fh.write(f"count={result['count']}\n")
            fh.write(f"has_changes={'true' if hosts else 'false'}\n")
    for e in errors:
        print(f"::error title=scope::{e}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
