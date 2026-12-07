#!/usr/bin/env python3
"""Turn the per-device JSON results written by the playbooks into Markdown.

Runs in the workflow with "if: always()", so a report exists even when a
playbook stopped on a failure.

Usage: report.py <phase> <out_dir> [--hosts h1,h2] [--chg CHG0000001]
  phase: plan | execute | verify | drift
Writes <out_dir>/<phase>.md, prints it, and appends it to $GITHUB_STEP_SUMMARY.
Exit code is always 0; the playbook's own exit code decides the job result.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

TITLES = {
    "plan": "Plan: intended vs running (read-only)",
    "execute": "Execution",
    "verify": "Post-change verification",
    "drift": "Drift check: main branch vs running state",
}


def fmt(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, list):
        return ", ".join(str(v) for v in value) or "[]"
    text = str(value)
    return text if len(text) <= 60 else text[:57] + "..."


def load_results(phase_dir: Path) -> dict:
    results = {}
    if phase_dir.is_dir():
        for f in sorted(phase_dir.glob("*.json")):
            results[f.stem] = json.loads(f.read_text(encoding="utf-8"))
    return results


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=list(TITLES))
    ap.add_argument("out_dir")
    ap.add_argument("--hosts", default="")
    ap.add_argument("--chg", default="")
    args = ap.parse_args()

    out = Path(args.out_dir)
    results = load_results(out / args.phase)
    unmanaged = results.pop("_unmanaged", None)
    expected = [h for h in args.hosts.split(",") if h] or sorted(results)

    lines = [f"## {TITLES[args.phase]}" + (f" · {args.chg}" if args.chg else ""), ""]
    lines += ["| Device | Result | Change types | Detail |", "| --- | --- | --- | --- |"]
    details = []
    for host in expected:
        r = results.get(host)
        if r is None:
            lines.append(f"| {host} | not run | - | stopped before this device |")
            continue
        lines.append(f"| {host} | {r.get('result', '?')} | {fmt(r.get('change_types'))} | {r.get('message', '')} |")
        changes = r.get("changes") or []
        checks = r.get("prechecks") or []
        if changes or checks:
            details.append(f"### {host}")
            if checks:
                details += ["", "| Pre-check | Result | Detail |", "| --- | --- | --- |"]
                details += [f"| {c['name']} | {c['result']} | {c.get('detail', '')} |" for c in checks]
            if changes:
                details += ["", "| Path | Action | Running | Intended |", "| --- | --- | --- | --- |"]
                details += [f"| `{c['path']}` | {c['action']} | {fmt(c['running'])} | {fmt(c['intended'])} |"
                            for c in changes]
            if r.get("backup"):
                details.append(f"\nBackup: `{r['backup']}`")
            details.append("")
    if unmanaged and unmanaged.get("hosts"):
        lines += ["", f"**Unmanaged running state (no device record in Git):** {', '.join(unmanaged['hosts'])}"]
    if details:
        lines += ["", *details]

    text = "\n".join(lines) + "\n"
    (out / f"{args.phase}.md").write_text(text, encoding="utf-8")
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
