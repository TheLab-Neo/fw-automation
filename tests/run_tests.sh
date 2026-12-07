#!/usr/bin/env bash
# End-to-end self-test of fw-automation against the sample data in tests/fixtures.
# Runs on a GitHub-hosted runner (self-test and release workflows) or locally:
#   bash tests/run_tests.sh
# Uses a throw-away FWLAB_ROOT, so it never touches /opt/fwlab.
set -euo pipefail

HERE="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
export FWLAB_ROOT="$WORK/fwlab" OUT_DIR="$WORK/out" ANSIBLE_CONFIG="$HERE/ansible.cfg"
PY="${PYTHON:-python3}"
pass() { echo "PASS  $*"; }
fail() { echo "FAIL  $*"; exit 1; }

cp -r "$HERE/tests/fixtures/intent" "$WORK/intent"
INTENT="$WORK/intent"
inv() { "$PY" "$HERE/scripts/build_inventory.py" --repo "$INTENT" --out "$WORK/inventory.yml" >/dev/null; }
play() { ansible-playbook -i "$WORK/inventory.yml" "$HERE/playbooks/$1" "${@:2}" >"$WORK/last.log" 2>&1; }
field() { "$PY" -c "import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])" "$@"; }

# 1. Validation accepts good data and rejects bad data
"$PY" "$HERE/scripts/validate_data.py" --repo "$INTENT" --schemas "$HERE/schemas" >/dev/null || fail "valid data rejected"
pass "validation accepts the sample data"
cp -r "$INTENT" "$WORK/bad"
sed -i 's/ip: 10.10.1.12/ip: 10.10.1.11/' "$WORK/bad/regions/emea/sites/lab01/devices/fw-lab01b.yml"
sed -i 's/panos_version: 11.1.4-h7/panos_version: 10.0.0/' "$WORK/bad/regions/apac/sites/blr01/devices/fw-blr01a.yml"
out="$("$PY" "$HERE/scripts/validate_data.py" --repo "$WORK/bad" --schemas "$HERE/schemas" || true)"
grep -q "already used by fw-lab01a" <<<"$out" || fail "duplicate IP not detected"
grep -q "is not approved" <<<"$out" || fail "unapproved version not detected"
pass "validation rejects duplicate IP and unapproved version"

# 2. Seed the simulated devices -> zero drift
inv
play seed.yml || { cat "$WORK/last.log"; fail "seed"; }
play drift.yml || { cat "$WORK/last.log"; fail "drift run"; }
[[ "$(field "$OUT_DIR/drift/summary.json" drift)" == "False" ]] || fail "drift after seed"
pass "seed gives zero drift"

# 3. Scope detection from a Git diff
git -C "$INTENT" init -q && git -C "$INTENT" add -A && git -C "$INTENT" -c user.email=t@t -c user.name=t commit -qm base
BASE="$(git -C "$INTENT" rev-parse HEAD)"
"$PY" "$HERE/scripts/make_change.py" --repo "$INTENT" --type upgrade --device fw-lab01a,fw-lab01b >/dev/null
git -C "$INTENT" -c user.email=t@t -c user.name=t commit -qam upgrade
HOSTS="$("$PY" "$HERE/scripts/changed_devices.py" --repo "$INTENT" --base "$BASE" --head HEAD \
        | "$PY" -c "import json,sys; print(','.join(json.load(sys.stdin)['hosts']))")"
[[ "$HOSTS" == "fw-lab01a,fw-lab01b" ]] || fail "scope was '$HOSTS'"
pass "changed_devices finds the HA pair"

# 4. Plan shows the upgrade, execute applies it passive-first, verify is clean
inv
rm -rf "$OUT_DIR"
play plan.yml -e "target_hosts=$HOSTS" || { cat "$WORK/last.log"; fail "plan"; }
grep -q upgrade "$OUT_DIR/plan/fw-lab01a.json" || fail "plan did not classify upgrade"
pass "plan classifies an upgrade"
play execute.yml -e "target_hosts=$HOSTS" -e chg=CHG0000001 -e upgrade_reboot_seconds=0 \
  || { cat "$WORK/last.log"; fail "execute"; }
grep -n "Execute approved change\|TASK \[Write execution result\]" "$WORK/last.log" >/dev/null
order="$(grep -o 'ok: \[fw-lab01[ab]\]' "$WORK/last.log" | head -1)"
[[ "$order" == "ok: [fw-lab01b]" ]] || fail "passive unit was not first ($order)"
pass "execute upgrades the passive unit first"
compgen -G "$FWLAB_ROOT/backups/fw-lab01a/*CHG0000001.yml" >/dev/null || fail "no backup taken"
pass "backup taken before the change"
play verify.yml -e "target_hosts=$HOSTS" || { cat "$WORK/last.log"; fail "verify"; }
pass "verify shows zero difference"

# 5. Execution refuses without a change number
if play execute.yml -e "target_hosts=$HOSTS"; then fail "ran without CHG"; fi
pass "execute refuses to run without a change number"

# 6. Simulated failure stops before changing anything else
"$PY" "$HERE/scripts/make_change.py" --repo "$INTENT" --type config --device fw-blr01a \
  --setting-key login_banner --setting-value "Lab banner changed by test" >/dev/null
inv
if play execute.yml -e target_hosts=fw-blr01a -e chg=CHG0000002 -e simulate_failure=true; then fail "simulated failure did not fail"; fi
[[ "$(field "$OUT_DIR/execute/fw-blr01a.json" result)" == "failed" ]] || fail "failure not recorded"
[[ ! -d "$FWLAB_ROOT/locks/panorama-apac" ]] || fail "lock not released"
pass "simulated failure is recorded and the lock released"

# 7. Provision creates a device and a bootstrap package
"$PY" "$HERE/scripts/make_change.py" --repo "$INTENT" --type provision --device fw-lab01c \
  --site emea/lab01 --mgmt-ip 10.10.1.13 >/dev/null
"$PY" "$HERE/scripts/validate_data.py" --repo "$INTENT" --schemas "$HERE/schemas" >/dev/null || fail "provisioned record invalid"
inv
play execute.yml -e target_hosts=fw-lab01c -e chg=CHG0000003 || { cat "$WORK/last.log"; fail "provision"; }
grep -q "ip-address=10.10.1.13" "$OUT_DIR/execute/bootstrap/fw-lab01c/config/init-cfg.txt" || fail "bootstrap"
pass "provision writes running state and a bootstrap package"

# 8. Out-of-band edit on the device is caught as drift; rollback restores the backup
git -C "$INTENT" checkout -q -- . && git -C "$INTENT" clean -qfd   # back to the committed upgrade
inv
sed -i 's/Activity is monitored and logged./Edited by hand!/' "$FWLAB_ROOT/state/fw-lab01a.yml"
rm -rf "$OUT_DIR"
play drift.yml || { cat "$WORK/last.log"; fail "drift run"; }
[[ "$(field "$OUT_DIR/drift/summary.json" drift)" == "True" ]] || fail "manual edit not detected"
grep -q "fw-lab01c" "$OUT_DIR/drift/_unmanaged.json" || fail "unmanaged device not detected"
pass "drift check catches a manual edit and an unmanaged device"
play rollback.yml -e target_hosts=fw-lab01a -e chg=CHG0000004 || { cat "$WORK/last.log"; fail "rollback"; }
grep -q "panos_version: 11.1.4-h7" "$FWLAB_ROOT/state/fw-lab01a.yml" || fail "rollback did not restore"
pass "rollback restores the pre-change backup"

"$PY" "$HERE/scripts/report.py" plan "$OUT_DIR" >/dev/null 2>&1 || true
echo "All tests passed."
