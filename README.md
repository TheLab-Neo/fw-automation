# fw-automation (lab)

Automation logic for the firewall platform pipeline: reusable GitHub workflows, validation scripts, schemas and Ansible playbooks. Callers in `fw-intent-config` pin to a release tag (`@vX.Y.Z`), so nothing changes for them until they move to a new tag by pull request.

| Path | Holds |
| --- | --- |
| `.github/workflows/validate.yml` | reusable: data validation (GitHub-hosted runner) |
| `.github/workflows/deploy.yml` | reusable: plan, CAB gate, change window, execute, verify, merge |
| `.github/workflows/drift.yml` | reusable: scheduled drift check |
| `.github/workflows/seed.yml`, `rollback.yml` | reusable: lab seed, runbook rollback |
| `.github/workflows/self-test.yml` | lint and end-to-end test of this repo |
| `.github/workflows/release.yml` | tag vX.Y.Z, then test, package and publish a GitHub Release |
| `scripts/` | validate_data, changed_devices, build_inventory, compare_state, make_change, report |
| `schemas/` | JSON Schemas for device, site, region, settings, software standard |
| `playbooks/` | plan, execute, verify, drift, seed, rollback + role `fwsim` |
| `tests/` | `run_tests.sh` and fixture data |

## Simulated firewalls

Each firewall is a YAML file on the lab VM: `/opt/fwlab/state/<host>.yml`. It holds the configuration (as Panorama would report it) plus a `_runtime` block (health, HA state, disk space) used by the pre-checks and never compared. Backups go to `/opt/fwlab/backups/<host>/`, locks to `/opt/fwlab/locks/`.

## Run locally

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt ansible-lint
bash tests/run_tests.sh
```

## Release

1. Update `VERSION` and `CHANGELOG.md` by pull request.
2. After merge: `git tag v0.2.0 && git push origin v0.2.0`.
3. In `fw-intent-config`, raise a PR that changes every `@v0.1.0` and `automation_ref: v0.1.0` to the new tag.
