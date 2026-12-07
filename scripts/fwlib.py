"""Shared helpers for the fw-automation lab scripts.

Reads the fw-intent-config repository layout:
  global/settings.yml
  global/software-standard.yml
  regions/<region>/region.yml
  regions/<region>/sites/<site>/site.yml
  regions/<region>/sites/<site>/devices/<hostname>.yml
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml


def load_yaml(path: Path):
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def dump_yaml(data, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("---\n")
        yaml.safe_dump(data, fh, sort_keys=False, default_flow_style=False)


@dataclass
class Device:
    hostname: str
    region: str
    site: str
    path: Path
    data: dict


@dataclass
class Site:
    name: str
    region: str
    path: Path
    data: dict
    devices: list = field(default_factory=list)


@dataclass
class Region:
    name: str
    path: Path
    data: dict
    sites: dict = field(default_factory=dict)


@dataclass
class IntentRepo:
    root: Path
    settings: dict
    software_standard: dict
    regions: dict

    def devices(self):
        for region in self.regions.values():
            for site in region.sites.values():
                yield from site.devices


def load_repo(root: str | os.PathLike) -> IntentRepo:
    root = Path(root)
    settings = load_yaml(root / "global" / "settings.yml")
    standard = load_yaml(root / "global" / "software-standard.yml")
    regions = {}
    for region_file in sorted(root.glob("regions/*/region.yml")):
        rname = region_file.parent.name
        region = Region(rname, region_file, load_yaml(region_file))
        for site_file in sorted(region_file.parent.glob("sites/*/site.yml")):
            sname = site_file.parent.name
            site = Site(sname, rname, site_file, load_yaml(site_file))
            for dev_file in sorted(site_file.parent.glob("devices/*.yml")):
                site.devices.append(
                    Device(dev_file.stem, rname, sname, dev_file, load_yaml(dev_file))
                )
            region.sites[sname] = site
        regions[rname] = region
    return IntentRepo(root, settings, standard, regions)
