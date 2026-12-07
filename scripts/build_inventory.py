#!/usr/bin/env python3
"""Generate the Ansible inventory from the device records in fw-intent-config.

Groups: all > region_<r> > site_<r>_<s> > hosts.
Variables:
  all:         global_settings, software_standard
  region_<r>:  region_cfg
  site_<r>_<s>: site_cfg
  host:        device (the device record as stored in Git)

The devices are simulated, so every host uses the local connection.

Usage: build_inventory.py --repo <path> --out <inventory.yml>
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fwlib import dump_yaml, load_repo  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    repo = load_repo(args.repo)
    children = {}
    for region in repo.regions.values():
        sites = {}
        for site in region.sites.values():
            sites[f"site_{region.name}_{site.name}"] = {
                "vars": {"site_cfg": site.data},
                "hosts": {d.hostname: {"device": d.data, "device_file": str(d.path.relative_to(repo.root))}
                          for d in site.devices},
            }
        children[f"region_{region.name}"] = {"vars": {"region_cfg": region.data}, "children": sites}

    inventory = {
        "all": {
            "vars": {
                "ansible_connection": "local",
                "ansible_python_interpreter": "{{ ansible_playbook_python }}",
                "global_settings": repo.settings,
                "software_standard": repo.software_standard,
            },
            "children": children,
        }
    }
    dump_yaml(inventory, Path(args.out))
    print(f"inventory written to {args.out}: {sum(1 for _ in repo.devices())} devices")
    return 0


if __name__ == "__main__":
    sys.exit(main())
