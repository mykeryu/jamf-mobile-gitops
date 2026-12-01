# jamf-mobile-gitops

iOS/iPadOS configuration managed as code: profiles live in Git, every change goes through a pull request, Terraform deploys to a **test ring** first, a **telemetry gate** checks that devices actually got the profiles, and only then (after human approval) does it deploy to **prod**. A nightly job catches anyone changing managed objects in the Jamf Pro console.

```
  PR opened ──► lint profiles ─► terraform fmt/validate ─► plan test + plan prod (read-only API client)
                                                                │  shown in the job summary
  merge to main ─────────────────────────────────────────────────┘
        │
        ▼
  apply ► Ring 0 (static group: lab devices)
        │
        ▼
  telemetry gate: UpdateInventory → poll installed profiles + check-in age
        │  fails → pipeline stops, prod untouched
        ▼
  ⏸  required reviewer approves the "prod" environment
        │
        ▼
  apply ► Ring 1 (smart group: supervised, not in Ring 0) ─► health report

  nightly ► terraform plan -detailed-exitcode on both rings ─► fails on console drift
```

## Repo layout

| Path | What it is |
|---|---|
| `profiles/catalog.yaml` | Which profiles exist. One list, deployed to every ring. |
| `profiles/*.mobileconfig` | The profile payloads (unsigned XML plists). Test deploys them verbatim. Prod gets the same files with ring-unique payload UUIDs stamped in (`payload_uuid_tag`), because Jamf rejects duplicate payload UUIDs. |
| `modules/mobile-baseline/` | Creates a ring group and scopes every catalog profile to it. |
| `environments/test`, `environments/prod` | One Terraform root + state per ring. Only `terraform.tfvars` differs. |
| `scripts/lint_profiles.py` | Fails CI on bad plists, duplicate UUIDs, embedded secrets, or catalog/file mismatches. |
| `scripts/rollout_gate.py` | The telemetry gate. Counts a device as compliant only if its inventory arrived after the apply (`--fresh-since`), because a changed profile keeps its name. Standard library only. |
| `bootstrap/` | One-time AWS setup: S3 state bucket + GitHub OIDC role (no static AWS keys). |
| `.github/workflows/pipeline.yml` | Lint → plan → test → gate → approval → prod, plus nightly drift. |

## Setup

### 1. Jamf Pro API roles and clients

Create these in **Settings › System › API roles and clients**.

**Role `terraform-write`:** Create/Read/Update/Delete for Mobile Device Configuration Profiles, Smart Mobile Device Groups, and Static Mobile Device Groups. Also Read and Create Mobile Devices, plus **Send Inventory Requests to Mobile Devices** (a Jamf Pro Server Action). The gate's UpdateInventory trigger uses the Classic API, which requires both of those last two.

**Role `terraform-read`:** the Read privileges only.

Then create two API clients: **`gitops-deploy`** (write role) and **`gitops-plan`** (read role). Copy each client secret when it's generated, because Jamf only shows it once.

### 2. AWS state backend (one time, from your Mac)

```bash
cd bootstrap
terraform init
terraform apply -var state_bucket_name=michaelmark-jamf-tfstate \
                -var github_repo=<you>/jamf-mobile-gitops
# note the outputs: state_bucket and role_arn
```

If your account already has the GitHub OIDC provider, add `-var create_oidc_provider=false`. The state for `bootstrap/` stays local, so keep it somewhere safe or delete the folder's state once you're done.

### 3. GitHub environments

In **Settings › Environments**, create four environments:

| Environment | Secrets | Protection |
|---|---|---|
| `test-plan` | `gitops-plan` client | none |
| `prod-plan` | `gitops-plan` client | none |
| `test` | `gitops-deploy` client | restrict to `main` branch |
| `prod` | `gitops-deploy` client | restrict to `main` + **Required reviewers: you** |

Each environment gets:
- **Secrets:** `JAMFPRO_CLIENT_ID`, `JAMFPRO_CLIENT_SECRET`
- **Variables:** `JAMFPRO_URL` (e.g. `https://yourlab.jamfcloud.com`)

Then set these **repository variables**: `AWS_ROLE_ARN`, `AWS_REGION` (e.g. `us-east-1`), and `STATE_BUCKET`. Optional ones: `GATE_MIN_COMPLIANCE` (default `1.0`) and `GATE_TIMEOUT_MINUTES` (default `20`).

Also protect `main` so it requires a PR and a passing **Lint & validate** check.

### 4. Put real devices in Ring 0

Edit `environments/test/terraform.tfvars` and add the Jamf Pro IDs of your lab iPhone/iPad to `device_ids`. The gate fails on an empty ring by design.

### 5. Replace the sample profiles with Jamf-exported ones

The provider only diff-suppresses plists that Jamf Pro itself generated. Profiles from iMazing, Apple Configurator, or hand-written ones will show a permanent diff on every plan. So for each profile:

1. Build it in the Jamf Pro console, unscoped.
2. Download it from Jamf. If it comes out signed, strip the signature: `security cms -D -i in.mobileconfig -o out.mobileconfig`
3. Drop it in `profiles/`, add it to `catalog.yaml`, and delete the console copy.

The two samples in this repo (`passcode`, `restrictions`) are fine for getting the pipeline green the first time.

### 6. Lock provider versions and push

```bash
cd environments/test
terraform init -backend=false
terraform providers lock -platform=linux_amd64 -platform=darwin_arm64
cp .terraform.lock.hcl ../prod/
git add -A && git commit -m "Initial mobile baseline" && git push
```

## Day-to-day: changing a profile

1. Branch, then edit the `.mobileconfig` (or add a new file plus a `catalog.yaml` entry).
2. Open a PR. The plan for both rings appears in the Actions job summary.
3. Merge. Test applies, and the gate waits for your lab devices to report the profile.
4. Approve the `prod` deployment in the Actions run.

**Rollback** = `git revert` the commit and merge. The same pipeline rolls it back, test first.

## Running locally

```bash
export TF_VAR_jamfpro_instance_fqdn=https://yourlab.jamfcloud.com
export TF_VAR_jamfpro_client_id=...  TF_VAR_jamfpro_client_secret=...
cd environments/test
terraform init -backend-config=bucket=<bucket> -backend-config=region=us-east-1
terraform plan

# gate on its own
JAMFPRO_URL=$TF_VAR_jamfpro_instance_fqdn JAMFPRO_CLIENT_ID=... JAMFPRO_CLIENT_SECRET=... \
python3 ../../scripts/rollout_gate.py --group "Ring 0 - Test Devices" \
  --profiles-json "$(terraform output -json profile_names)" --trigger-inventory
```

## One Jamf instance or two?

**One instance (default):** the rings coexist. Test profiles carry a `[TEST] ` prefix and use the exported UUIDs. Prod profiles get `payload_uuid_tag` stamped into their UUIDs, and the prod smart group excludes Ring 0 members, so a device never gets both copies. Prod stays empty until a second supervised device is enrolled.

**Two instances:** point the `prod*` environments' `JAMFPRO_URL` at the second instance, and remove the "not member of" criterion from `environments/prod/terraform.tfvars`.

## Provider notes

- The pinned provider is `~> 0.43.0`. Resource names changed after 0.18, so check the provider docs before you bump it.
- `token_refresh_buffer_period_seconds = 30` is set because the provider's default 300-second buffer exceeds this instance's API token lifetime.

## Next steps

- **Zero-touch:** manage a mobile PreStage enrollment (ADE) with `jamfpro_mobile_device_prestage_enrollment` and scope Ring 0 to it.
- **Apps:** add managed App Store apps to the catalog, with the same rings and gate.
- **Declarative Device Management:** move passcode and restrictions to DDM configurations as Jamf's Terraform coverage for them matures.
- **Android:** mirror the pattern against Android Enterprise policies in your Intune or Workspace ONE tenant.
