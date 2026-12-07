#!/usr/bin/env python3
"""Apply a requested platform change to the fw-intent-config working tree.

Used by the request-change workflow (the ServiceNow stand-in). It only edits
files; the workflow commits them and opens the pull request.

Change types
  upgrade       set software.panos_version (default: the platform's target version)
  config        set one system setting override on the device
  provision     create a new device record in <region>/<site>
  decommission  set status: decommissioned

Usage examples
  make_change.py --repo . --type upgrade --device fw-lab01a [--version 11.1.6-h3]
  make_change.py --repo . --type config --device fw-lab01a --setting-key login_banner --setting-value "..."
  make_change.py --repo . --type provision --device fw-lab01c --site emea/lab01 --mgmt-ip 10.10.1.13
  make_change.py --repo . --type decommission --device fw-blr01a
Prints a Markdown summary of the change on stdout.
"""
from __future__ import annotations

import argparse
import ipaddress
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fwlib import dump_yaml, load_repo  # noqa: E402

LIST_SETTINGS = {"dns_servers", "ntp_servers", "syslog_servers"}


def fail(msg: str) -> int:
    print(f"::error title=request::{msg}")
    print(msg, file=sys.stderr)
    return 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--type", required=True, choices=["upgrade", "config", "provision", "decommission"])
    ap.add_argument("--device", required=True, help="hostname; comma-separated list allowed except for provision")
    ap.add_argument("--version", default="")
    ap.add_argument("--setting-key", default="")
    ap.add_argument("--setting-value", default="")
    ap.add_argument("--site", default="", help="region/site, for provision")
    ap.add_argument("--mgmt-ip", default="")
    ap.add_argument("--platform", default="vm-series")
    args = ap.parse_args()

    repo = load_repo(args.repo)
    devices = {d.hostname: d for d in repo.devices()}
    standard = repo.software_standard["platforms"]

    if args.type == "provision":
        if args.device in devices:
            return fail(f"{args.device} already has a device record")
        try:
            region_name, site_name = args.site.split("/")
            site = repo.regions[region_name].sites[site_name]
        except (ValueError, KeyError):
            return fail(f"site '{args.site}' not found; use region/site, for example emea/lab01")
        if not args.mgmt_ip:
            return fail("provision needs --mgmt-ip")
        if args.platform not in standard:
            return fail(f"platform {args.platform} is not in the software standard")
        subnet = ipaddress.ip_network(site.data["mgmt_subnet"], strict=False)
        record = {
            "hostname": args.device,
            "status": "in-service",
            "platform": args.platform,
            "role": "edge",
            "management": {"ip": args.mgmt_ip, "prefix_length": subnet.prefixlen,
                           "gateway": site.data["mgmt_gateway"]},
            "panorama": {"device_group": f"{region_name}-{site_name}",
                         "template_stack": f"{region_name}-{site_name}-stack"},
            "software": {"panos_version": args.version or standard[args.platform]["target"]},
            "ha": {"enabled": False},
            "settings": {},
        }
        path = site.path.parent / "devices" / f"{args.device}.yml"
        dump_yaml(record, path)
        print(f"- New device record `{path.relative_to(repo.root)}`")
        print(f"- Platform {args.platform}, PAN-OS {record['software']['panos_version']}, mgmt {args.mgmt_ip}")
        return 0

    names = [n.strip() for n in args.device.split(",") if n.strip()]
    for name in names:
        rc = change_one(args, devices.get(name), name, repo, standard)
        if rc:
            return rc
    return 0


def change_one(args, dev, name, repo, standard) -> int:
    if dev is None:
        return fail(f"{name} has no device record")
    data = dev.data
    rel = dev.path.relative_to(repo.root)

    if args.type == "upgrade":
        target = args.version or standard[data["platform"]]["target"]
        old = data["software"]["panos_version"]
        if old == target:
            return fail(f"{name} already runs {target}")
        data["software"]["panos_version"] = target
        print(f"- `{rel}`: PAN-OS {old} -> {target}")
        if data["ha"]["enabled"]:
            print(f"  - HA unit; include peer {data['ha']['peer']} in the same change (passive unit is upgraded first)")
    elif args.type == "config":
        key = args.setting_key
        if not key:
            return fail("config needs --setting-key")
        value = args.setting_value
        if key in LIST_SETTINGS:
            value = [v.strip() for v in value.split(",") if v.strip()]
        settings = data.get("settings") or {}
        old = settings.get(key, "(inherited)")
        settings[key] = value
        data["settings"] = settings
        print(f"- `{rel}`: settings.{key}: {old} -> {value}")
    elif args.type == "decommission":
        if data["status"] == "decommissioned":
            return fail(f"{name} is already decommissioned")
        old = data["status"]
        data["status"] = "decommissioned"
        print(f"- `{rel}`: status {old} -> decommissioned")

    dump_yaml(data, dev.path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
