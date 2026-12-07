# Changelog

All releases are tagged vX.Y.Z on main. Callers in fw-intent-config pin to a tag.

## 0.1.0

- Reusable workflows: validate, deploy (plan, CAB gate, change window, execute, verify, merge), drift, seed, rollback.
- Playbooks: plan, execute (HA passive first, stop on failure, backup, lock), verify, drift, seed, rollback.
- Validation: schema, references, software standard, management IP plan, HA pairing, uniqueness.
- Simulated firewalls as running-state files under /opt/fwlab/state.
