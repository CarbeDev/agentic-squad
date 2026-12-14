# End-to-End Demonstration

A fresh installation of CarbeTech Factory can run a deterministic, zero-credential end-to-end multi-project demonstration using in-memory GitHub state and a mock provider backend.

## Run the Demonstration

```bash
# With Nix:
nix --extra-experimental-features "nix-command flakes" develop --command python3 -m factory demo --config config

# Or in a Python environment with PyYAML installed:
python3 -m factory demo --config config
```

## What the Demonstration Executes

1. **Declarative Config Reconstruction:** Loads `config/organization.yaml`, `workflows.yaml`, `policies.yaml`, `agents.yaml`, and all 7 project registrations under `config/projects/`.
2. **Multi-Project Work Seeding:**
   - **Hailing** (Fast Track, `type:docs`, `risk:low`)
   - **Burnary** (Bug Fix, `type:bug`, `risk:low`)
   - **Sentinel** (Critical, `type:security`, `risk:critical`, domains `["payments", "auth"]`)
3. **Continuous Event Ingestion (GitHub-native):**
   - Ingests a Dependabot alert for **Pivoine** and a duplicate alert with the same fingerprint.
   - Creates issue #1 for the first event and deduplicates the second.
4. **Autonomous Execution & Governance:**
   - **Hailing** runs `development → review → ci → merge` and auto-merges cleanly without interrupting Kevin.
   - **Burnary** runs `reproduction → regression_tests → development → review → ci → merge` with strict test-before-code separation and auto-merges cleanly.
   - **Sentinel** progresses through `refinement → architecture_review → specification → specification_review → acceptance_tests → development → code_review → security_review → preview_validation` and **halts at `human_approval`**, refusing to merge until Kevin signs a verified SHA-bound approval.
5. **Founder Verification & Completion:**
   - Kevin issues a verified HMAC-SHA256 approval bound to Sentinel PR #1's exact `head_sha`.
   - Sentinel completes `release` and merges PR #1.
6. **Observability & Daily Reporting:**
   - Exports Burnary-compatible JSONL execution records.
   - Computes organization-wide metrics (completed tasks, average lead time, actual vs. estimated vs. unknown cost, intervention rate, acceptance rate).
   - Generates Alexandra's daily engineering report.
