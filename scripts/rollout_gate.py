#!/usr/bin/env python3
"""Telemetry gate: block promotion to prod until the test ring proves healthy.

After Terraform applies profiles to the test ring, this script:
  1. Gets an OAuth token from Jamf Pro (API client credentials).
  2. Looks up every device in the ring group.
  3. Optionally sends an UpdateInventory MDM command so devices report fresh state.
  4. Polls each device's installed configuration profiles and last inventory
     time until enough devices report every expected profile, or the timeout hits.

A device is:
  compliant  - inventory reported after --fresh-since AND every expected
               profile is installed
  awaiting   - checked in recently, but its last inventory predates the deploy,
               so it can't yet prove it has the new version of a profile
  pending    - fresh inventory, but one or more expected profiles missing
  stale      - no inventory within --stale-hours (excluded from the ratio,
               because we can't tell what it has; reported so you can chase it)

Why --fresh-since matters: the gate matches profiles by name, and a changed
profile keeps its name. Without a freshness cutoff, inventory taken before the
deploy would show the old version and still count as compliant.

Exit 0 when compliant / (compliant + awaiting + pending) >= --min-compliance,
else 1.
That exit code is what stops the prod job in the pipeline.

Standard library only. Credentials come from environment variables:
  JAMFPRO_URL, JAMFPRO_CLIENT_ID, JAMFPRO_CLIENT_SECRET
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field


class JamfClient:
    def __init__(self, base_url: str, client_id: str, client_secret: str, timeout: int = 30):
        self.base_url = base_url.rstrip("/")
        self.client_id = client_id
        self.client_secret = client_secret
        self.timeout = timeout
        self._token: str | None = None
        self._token_expiry = 0.0

    def _token_header(self) -> str:
        # Refresh 60s early; Jamf OAuth tokens can't be extended, only re-issued.
        if not self._token or time.time() > self._token_expiry - 60:
            body = urllib.parse.urlencode({
                "grant_type": "client_credentials",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            }).encode()
            req = urllib.request.Request(
                f"{self.base_url}/api/oauth/token", data=body, method="POST",
                headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.load(resp)
            self._token = data["access_token"]
            self._token_expiry = time.time() + int(data.get("expires_in", 300))
        return f"Bearer {self._token}"

    def request(self, method: str, path: str) -> dict:
        req = urllib.request.Request(
            f"{self.base_url}{path}", method=method,
            headers={"Authorization": self._token_header(), "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            raw = resp.read()
        return json.loads(raw) if raw.strip().startswith(b"{") else {}

    # --- Classic API helpers ------------------------------------------------

    def group_device_ids(self, group_name: str) -> list[int]:
        quoted = urllib.parse.quote(group_name, safe="")
        data = self.request("GET", f"/JSSResource/mobiledevicegroups/name/{quoted}")
        devices = data.get("mobile_device_group", {}).get("mobile_devices", [])
        if isinstance(devices, dict):  # single-item quirk in some Classic API responses
            devices = devices.get("mobile_device", [])
            devices = devices if isinstance(devices, list) else [devices]
        return [int(d["id"]) for d in devices]

    def update_inventory(self, device_ids: list[int]) -> None:
        ids = ",".join(str(i) for i in device_ids)
        self.request("POST", f"/JSSResource/mobiledevicecommands/command/UpdateInventory/id/{ids}")

    def device_state(self, device_id: int) -> tuple[str, int, set[str]]:
        data = self.request("GET", f"/JSSResource/mobiledevices/id/{device_id}/subset/General&ConfigurationProfiles")
        md = data.get("mobile_device", {})
        general = md.get("general", {})
        profiles = md.get("configuration_profiles", [])
        if isinstance(profiles, dict):
            profiles = profiles.get("configuration_profile", [])
            profiles = profiles if isinstance(profiles, list) else [profiles]
        names = {str(p.get("display_name", "")).strip().lower() for p in profiles}
        return (
            general.get("name") or general.get("device_name") or f"id {device_id}",
            int(general.get("last_inventory_update_epoch") or 0),
            names,
        )


@dataclass
class DeviceResult:
    device_id: int
    name: str
    status: str
    hours_since_inventory: float | None
    missing: list[str] = field(default_factory=list)


def evaluate(client: JamfClient, device_ids: list[int], expected: list[str], stale_hours: float,
             fresh_since_ms: float = 0) -> list[DeviceResult]:
    now_ms = time.time() * 1000
    results = []
    for did in device_ids:
        try:
            name, last_inv_ms, installed = client.device_state(did)
        except urllib.error.HTTPError as exc:
            results.append(DeviceResult(did, f"id {did}", "error", None, [f"HTTP {exc.code}"]))
            continue
        age_h = (now_ms - last_inv_ms) / 3_600_000 if last_inv_ms else None
        missing = [p for p in expected if p.strip().lower() not in installed]
        if age_h is None or age_h > stale_hours:
            status = "stale"
        elif last_inv_ms < fresh_since_ms:
            status = "awaiting"
        elif missing:
            status = "pending"
        else:
            status = "compliant"
        results.append(DeviceResult(did, name, status, age_h, missing))
    return results


def ratio(results: list[DeviceResult]) -> float | None:
    counted = [r for r in results if r.status in ("compliant", "awaiting", "pending", "error")]
    if not counted:
        return None
    return sum(r.status == "compliant" for r in counted) / len(counted)


def summary_markdown(group: str, results: list[DeviceResult], r: float | None, threshold: float, passed: bool,
                     fresh_since_ms: float = 0) -> str:
    icon = {"compliant": "✅", "awaiting": "🕒", "pending": "⏳", "stale": "💤", "error": "❌"}
    lines = [
        f"### Rollout gate: {'PASSED' if passed else 'FAILED'}",
        "",
        f"Ring **{group}**: compliance **{'n/a' if r is None else f'{r:.0%}'}** (threshold {threshold:.0%})",
        "",
        *([f"Counting only inventory reported after {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(fresh_since_ms / 1000))}.", ""]
          if fresh_since_ms else []),
        "| Device | Status | Last inventory | Missing profiles |",
        "|---|---|---|---|",
    ]
    for d in sorted(results, key=lambda x: x.status):
        age = "never" if d.hours_since_inventory is None else f"{d.hours_since_inventory:.1f} h ago"
        lines.append(f"| {d.name} | {icon.get(d.status, '')} {d.status} | {age} | {', '.join(d.missing) or '-'} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--group", required=True, help="Ring group name in Jamf Pro")
    ap.add_argument("--profiles-json", required=True, help='JSON list of expected profile names, e.g. from `terraform output -json profile_names`')
    ap.add_argument("--min-compliance", type=float, default=1.0, help="Fraction of reporting devices that must be compliant (default 1.0)")
    ap.add_argument("--timeout-minutes", type=float, default=20)
    ap.add_argument("--poll-seconds", type=float, default=60)
    ap.add_argument("--stale-hours", type=float, default=24, help="Inventory older than this = stale, excluded from the ratio")
    ap.add_argument("--trigger-inventory", action="store_true", help="Send UpdateInventory to the ring before polling")
    ap.add_argument("--fresh-since", type=float, default=0,
                    help="Unix time (seconds) of the deploy. Inventory older than this can't count as compliant. "
                         "Pair with --trigger-inventory, or devices wait for their own inventory schedule.")
    ap.add_argument("--allow-empty", action="store_true", help="Pass if the ring has no devices (not recommended)")
    args = ap.parse_args()

    try:
        client = JamfClient(os.environ["JAMFPRO_URL"], os.environ["JAMFPRO_CLIENT_ID"], os.environ["JAMFPRO_CLIENT_SECRET"])
    except KeyError as exc:
        print(f"Missing environment variable {exc}", file=sys.stderr)
        return 2

    expected = json.loads(args.profiles_json)
    print(f"Expecting {len(expected)} profile(s): {', '.join(expected)}")

    try:
        device_ids = client.group_device_ids(args.group)
    except urllib.error.HTTPError as exc:
        hint = " (group not found; check the name)" if exc.code == 404 else " (check the API client's privileges)" if exc.code in (401, 403) else ""
        print(f"FAIL: couldn't read ring group '{args.group}': HTTP {exc.code}{hint}", file=sys.stderr)
        return 1
    print(f"Ring '{args.group}' has {len(device_ids)} device(s).")
    if not device_ids:
        msg = "Ring is empty, so there is nothing to validate against."
        print(("WARNING: " if args.allow_empty else "FAIL: ") + msg)
        return 0 if args.allow_empty else 1

    if args.trigger_inventory:
        # Best effort: a refused trigger only slows the gate down, it doesn't
        # make the ring less healthy, so warn and keep polling.
        try:
            client.update_inventory(device_ids)
            print("Sent UpdateInventory to the ring.")
        except urllib.error.HTTPError as exc:
            hint = ""
            if exc.code in (401, 403):
                hint = (" The API role needs 'Create Mobile Devices' and 'Send Inventory Requests to Mobile Devices'"
                        " (Jamf Pro Server Actions); privilege changes apply to the next token.")
            elif exc.code in (404, 410):
                hint = " This Jamf Pro version may have removed the Classic UpdateInventory command."
            print(f"WARNING: UpdateInventory refused (HTTP {exc.code}); polling on the devices' own schedule.{hint}")

    deadline = time.time() + args.timeout_minutes * 60
    while True:
        results = evaluate(client, device_ids, expected, args.stale_hours, args.fresh_since * 1000)
        r = ratio(results)
        counts = {s: sum(x.status == s for x in results) for s in ("compliant", "awaiting", "pending", "stale", "error")}
        print(f"[{time.strftime('%H:%M:%S')}] compliance={'n/a' if r is None else f'{r:.0%}'} {counts}")
        passed = r is not None and r >= args.min_compliance
        if passed or time.time() >= deadline:
            break
        time.sleep(args.poll_seconds)

    report = summary_markdown(args.group, results, r, args.min_compliance, passed, args.fresh_since * 1000)
    print(report)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(report)

    if r is None:
        print("FAIL: every device in the ring is stale, so health can't be judged.")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
