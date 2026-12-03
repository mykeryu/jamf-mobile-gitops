#!/usr/bin/env python3
"""Lint .mobileconfig files before they reach Jamf Pro.

Fails the pipeline on:
  * files that aren't valid unsigned XML plists
  * missing top-level / per-payload required keys
  * duplicate PayloadUUIDs or top-level PayloadIdentifiers across the repo
  * keys that look like embedded secrets (passwords, private keys, PKCS#12)
  * catalog.yaml entries pointing at files that don't exist, or profiles
    sitting in the folder that no catalog entry deploys

Standard library only, so it runs on any CI runner without pip installs.

Usage: python3 scripts/lint_profiles.py profiles
"""

from __future__ import annotations

import plistlib
import re
import sys
from pathlib import Path

TOP_LEVEL_REQUIRED = ["PayloadType", "PayloadVersion", "PayloadIdentifier", "PayloadUUID", "PayloadContent"]
PAYLOAD_REQUIRED = ["PayloadType", "PayloadVersion", "PayloadIdentifier", "PayloadUUID"]
SECRET_KEY_PATTERN = re.compile(r"(password|passphrase|secret|privatekey|sharedsecret)", re.IGNORECASE)
SECRET_PAYLOAD_TYPES = {"com.apple.security.pkcs12"}
UUID_PATTERN = re.compile(r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$")


def find_secret_keys(obj, path="") -> list[str]:
    hits = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            here = f"{path}.{k}" if path else k
            if SECRET_KEY_PATTERN.search(k) and isinstance(v, (str, bytes)) and v and v != "WIFI_PASSWORD_PLACEHOLDER":
                hits.append(here)
            hits.extend(find_secret_keys(v, here))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            hits.extend(find_secret_keys(v, f"{path}[{i}]"))
    return hits


def catalog_files(catalog: Path) -> list[str]:
    """Pull `file:` values out of catalog.yaml without needing PyYAML."""
    return re.findall(r"^\s+file:\s*['\"]?([^'\"\s#]+)", catalog.read_text(), re.MULTILINE)


def lint(profiles_dir: Path) -> list[str]:
    errors: list[str] = []
    seen_uuids: dict[str, str] = {}
    seen_identifiers: dict[str, str] = {}
    files = sorted(profiles_dir.glob("*.mobileconfig"))

    if not files:
        errors.append(f"{profiles_dir}: no .mobileconfig files found")

    for f in files:
        raw = f.read_bytes()
        if not raw.lstrip().startswith(b"<?xml") and not raw.lstrip().startswith(b"<plist"):
            errors.append(f"{f.name}: not an XML plist (signed profiles must be committed unsigned)")
            continue
        try:
            doc = plistlib.loads(raw)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{f.name}: invalid plist ({exc})")
            continue

        for key in TOP_LEVEL_REQUIRED:
            if key not in doc:
                errors.append(f"{f.name}: missing top-level {key}")
        if doc.get("PayloadType") != "Configuration":
            errors.append(f"{f.name}: top-level PayloadType must be 'Configuration'")

        content = doc.get("PayloadContent") or []
        if not isinstance(content, list) or not content:
            errors.append(f"{f.name}: PayloadContent must be a non-empty array")
            content = []

        all_uuids = [("top-level", doc.get("PayloadUUID"))]
        for i, payload in enumerate(content):
            for key in PAYLOAD_REQUIRED:
                if key not in payload:
                    errors.append(f"{f.name}: payload[{i}] missing {key}")
            if payload.get("PayloadType") in SECRET_PAYLOAD_TYPES:
                errors.append(f"{f.name}: payload[{i}] embeds a certificate identity; deliver it via Jamf/ADCS/SCEP instead")
            all_uuids.append((f"payload[{i}]", payload.get("PayloadUUID")))

        for where, u in all_uuids:
            if not u:
                continue
            if not UUID_PATTERN.match(str(u)):
                errors.append(f"{f.name}: {where} PayloadUUID '{u}' is not a UUID")
            key = str(u).upper()
            if key in seen_uuids:
                errors.append(f"{f.name}: {where} PayloadUUID duplicates one in {seen_uuids[key]}")
            seen_uuids[key] = f.name

        ident = doc.get("PayloadIdentifier")
        if ident:
            if ident in seen_identifiers:
                errors.append(f"{f.name}: PayloadIdentifier '{ident}' duplicates {seen_identifiers[ident]}")
            seen_identifiers[ident] = f.name

        for hit in find_secret_keys(doc):
            errors.append(f"{f.name}: '{hit}' looks like an embedded secret; never commit credentials to Git")

    catalog = profiles_dir / "catalog.yaml"
    if not catalog.exists():
        errors.append(f"{catalog}: missing")
    else:
        referenced = catalog_files(catalog)
        if not referenced:
            errors.append("catalog.yaml: no profiles listed")
        for name in referenced:
            if not (profiles_dir / name).exists():
                errors.append(f"catalog.yaml: references {name}, which does not exist")
        for f in files:
            if f.name not in referenced:
                errors.append(f"{f.name}: not listed in catalog.yaml (it would never be deployed)")

    return errors


def main() -> int:
    profiles_dir = Path(sys.argv[1] if len(sys.argv) > 1 else "profiles")
    errors = lint(profiles_dir)
    if errors:
        print(f"Profile lint FAILED ({len(errors)} issue(s)):")
        for e in errors:
            print(f"  ✗ {e}")
        return 1
    count = len(list(profiles_dir.glob("*.mobileconfig")))
    print(f"Profile lint passed: {count} profile(s) OK.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
