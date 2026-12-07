#!/usr/bin/env python3
"""Validate fw-intent-config data: schema, references, standards, uniqueness.

Layers (same order as the HLD):
  1. YAML syntax           (yamllint runs before this script; parse errors are caught here too)
  2. Schema                (JSON Schema per file type)
  3. References            (folder layout, site gateway/subnet, HA peer, Panorama naming)
  4. Standards             (software standard, management IP ranges)
  5. Uniqueness            (hostnames, management IPs)

Exit code 0 = valid, 1 = errors found. Findings are printed as GitHub
annotations and written as a Markdown table to $GITHUB_STEP_SUMMARY.

Usage: validate_data.py --repo <path to fw-intent-config> --schemas <path to schemas>
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import sys
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fwlib import load_repo  # noqa: E402


class Findings:
    def __init__(self, root: Path):
        self.root = root
        self.items: list[tuple[str, str, str, str]] = []  # level, layer, file, message

    def add(self, level: str, layer: str, path: Path | str, msg: str) -> None:
        rel = str(Path(path).resolve().relative_to(self.root.resolve())) if path else "-"
        self.items.append((level, layer, rel, msg))

    def error(self, layer, path, msg):
        self.add("error", layer, path, msg)

    def warning(self, layer, path, msg):
        self.add("warning", layer, path, msg)

    @property
    def errors(self):
        return [i for i in self.items if i[0] == "error"]


def build_validators(schema_dir: Path) -> dict:
    registry = Registry()
    schemas = {}
    for f in sorted(schema_dir.glob("*.schema.json")):
        schema = json.loads(f.read_text(encoding="utf-8"))
        schemas[f.name] = schema
        registry = registry.with_resource(schema["$id"], Resource.from_contents(schema))
    return {
        name: Draft202012Validator(schema, registry=registry, format_checker=FormatChecker())
        for name, schema in schemas.items()
    }


def check_schema(validators, name, data, path, findings):
    for err in sorted(validators[name].iter_errors(data), key=lambda e: list(e.path)):
        loc = "/".join(str(p) for p in err.path) or "(root)"
        findings.error("schema", path, f"{loc}: {err.message}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--schemas", required=True)
    args = ap.parse_args()

    root = Path(args.repo)
    findings = Findings(root)

    # Layer 1: every YAML file must parse.
    for f in sorted(root.rglob("*.yml")):
        if ".github" in f.parts:
            continue
        try:
            with open(f, encoding="utf-8") as fh:
                yaml.safe_load(fh)
        except yaml.YAMLError as exc:
            findings.error("syntax", f, f"YAML parse error: {exc}")
    if findings.errors:
        return report(findings)

    repo = load_repo(root)
    validators = build_validators(Path(args.schemas))

    # Layer 2: schema.
    check_schema(validators, "settings.schema.json", repo.settings.get("system", {}),
                 root / "global" / "settings.yml", findings)
    check_schema(validators, "software-standard.schema.json", repo.software_standard,
                 root / "global" / "software-standard.yml", findings)
    for region in repo.regions.values():
        check_schema(validators, "region.schema.json", region.data, region.path, findings)
        for site in region.sites.values():
            check_schema(validators, "site.schema.json", site.data, site.path, findings)
            for dev in site.devices:
                check_schema(validators, "device.schema.json", dev.data, dev.path, findings)
    if findings.errors:
        return report(findings)

    platforms = repo.software_standard.get("platforms", {})
    for pname, pdata in platforms.items():
        if pdata["target"] not in pdata["approved"]:
            findings.error("standards", root / "global" / "software-standard.yml",
                           f"{pname}: target {pdata['target']} is not in the approved list")

    hostnames: dict[str, object] = {}
    mgmt_ips: dict[str, object] = {}
    all_devices = {d.hostname: d for d in repo.devices()}

    for region in repo.regions.values():
        # Layer 3: references.
        if region.data["region"] != region.name:
            findings.error("references", region.path,
                           f"region '{region.data['region']}' does not match folder '{region.name}'")
        ranges = [ipaddress.ip_network(r, strict=False) for r in region.data["mgmt_ranges"]]
        for site in region.sites.values():
            if site.data["site"] != site.name:
                findings.error("references", site.path,
                               f"site '{site.data['site']}' does not match folder '{site.name}'")
            subnet = ipaddress.ip_network(site.data["mgmt_subnet"], strict=False)
            if not any(subnet.subnet_of(r) for r in ranges):
                findings.error("standards", site.path,
                               f"mgmt_subnet {subnet} is outside the region ranges {region.data['mgmt_ranges']}")
            for dev in site.devices:
                d = dev.data
                if d["hostname"] != dev.hostname:
                    findings.error("references", dev.path,
                                   f"hostname '{d['hostname']}' does not match file name '{dev.hostname}.yml'")
                if not d["hostname"].startswith(f"fw-{site.name}"):
                    findings.error("standards", dev.path,
                                   f"hostname must start with 'fw-{site.name}' (site naming standard)")
                expected_dg = f"{region.name}-{site.name}"
                if d["panorama"]["device_group"] != expected_dg:
                    findings.error("standards", dev.path,
                                   f"device_group must be '{expected_dg}'")
                if d["panorama"]["template_stack"] != f"{expected_dg}-stack":
                    findings.error("standards", dev.path,
                                   f"template_stack must be '{expected_dg}-stack'")
                ip = ipaddress.ip_address(d["management"]["ip"])
                if ip not in subnet:
                    findings.error("standards", dev.path,
                                   f"management ip {ip} is outside site subnet {subnet}")
                if d["management"]["prefix_length"] != subnet.prefixlen:
                    findings.error("references", dev.path,
                                   f"prefix_length {d['management']['prefix_length']} does not match site subnet /{subnet.prefixlen}")
                if d["management"]["gateway"] != site.data["mgmt_gateway"]:
                    findings.error("references", dev.path,
                                   f"gateway {d['management']['gateway']} does not match site gateway {site.data['mgmt_gateway']}")

                # Layer 4: software standard.
                plat = platforms.get(d["platform"])
                if plat is None:
                    findings.error("standards", dev.path,
                                   f"platform '{d['platform']}' is not in the software standard")
                elif d["software"]["panos_version"] not in plat["approved"]:
                    findings.error("standards", dev.path,
                                   f"PAN-OS {d['software']['panos_version']} is not approved for {d['platform']} "
                                   f"(approved: {', '.join(plat['approved'])})")
                elif d["software"]["panos_version"] != plat["target"] and d["status"] == "in-service":
                    findings.warning("standards", dev.path,
                                     f"PAN-OS {d['software']['panos_version']} is approved but not the target {plat['target']}")

                # HA pairing.
                if d["ha"]["enabled"]:
                    peer = all_devices.get(d["ha"]["peer"])
                    if peer is None:
                        findings.error("references", dev.path, f"HA peer '{d['ha']['peer']}' has no device record")
                    else:
                        p = peer.data
                        if peer.site != site.name or peer.region != region.name:
                            findings.error("references", dev.path, "HA peer must be in the same site")
                        if not p["ha"]["enabled"] or p["ha"].get("peer") != dev.hostname:
                            findings.error("references", dev.path, "HA peer does not point back to this device")
                        if p["ha"].get("priority") == d["ha"]["priority"]:
                            findings.error("references", dev.path, "HA peers must have different priorities")
                        if p["platform"] != d["platform"]:
                            findings.error("references", dev.path, "HA peers must be the same platform")
                        if p["software"]["panos_version"] != d["software"]["panos_version"]:
                            findings.warning("references", dev.path,
                                             f"HA peers run different versions ({d['software']['panos_version']} vs "
                                             f"{p['software']['panos_version']}): fine during an upgrade, not as a steady state")

                # Layer 5: uniqueness (decommissioned devices release their IP).
                if dev.hostname in hostnames:
                    findings.error("uniqueness", dev.path, f"duplicate hostname {dev.hostname}")
                hostnames[dev.hostname] = dev
                if d["status"] != "decommissioned":
                    key = str(ip)
                    if key in mgmt_ips:
                        findings.error("uniqueness", dev.path,
                                       f"management ip {key} already used by {mgmt_ips[key].hostname}")
                    mgmt_ips[key] = dev

    return report(findings)


def report(findings: Findings) -> int:
    for level, layer, path, msg in findings.items:
        print(f"::{level} file={path},title={layer}::{msg}")
    errors = len(findings.errors)
    warnings = len(findings.items) - errors
    lines = ["## Data validation", ""]
    if not findings.items:
        lines.append("All checks passed: syntax, schema, references, standards, uniqueness.")
    else:
        lines.append(f"**{errors} error(s), {warnings} warning(s)**")
        lines += ["", "| Level | Layer | File | Finding |", "| --- | --- | --- | --- |"]
        lines += [f"| {lv} | {la} | `{p}` | {m} |" for lv, la, p, m in findings.items]
    summary = "\n".join(lines) + "\n"
    print(summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(summary)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
