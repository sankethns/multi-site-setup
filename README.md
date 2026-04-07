# ONTAP Multi-Site Automation Script

A production-grade Python automation script for configuring 2-site or 3-site NetApp ONTAP setups using the `netapp-ontap` REST client library, driven entirely by a YAML configuration file.

## Table of Contents

1. [Overview](#overview)
2. [Prerequisites](#prerequisites)
3. [Installation](#installation)
4. [Configuration (YAML Schema)](#configuration-yaml-schema)
5. [Usage](#usage)
6. [Phases](#phases)
7. [Troubleshooting](#troubleshooting)
8. [Design Decisions](#design-decisions)

---

## Overview

The `ontap_setup` package automates the complete configuration of an ONTAP multi-site SnapMirror Active Sync environment, including:

- SVM renaming on secondary/tertiary sites
- Intercluster LIF discovery, deletion, and creation
- Cluster and SVM peering (bilateral)
- iSCSI service enablement and LIF creation
- Advanced settings (SMBv1 disable, HTTP enable)
- ONTAP Mediator configuration
- End-to-end validation with AutomatedFailOver consistency groups

Every phase is **idempotent** — re-running any phase skips already-completed steps. The script uses only the ONTAP REST API via the `netapp-ontap` Python client (v9.18.1.0).

### Project Structure

```
ontap_setup.py                  # Backward-compatible entry point
ontap_setup/                    # Main package
├── __init__.py
├── __main__.py                 # CLI (python -m ontap_setup)
├── config.py                   # Pydantic models & YAML schema
├── helpers.py                  # Shared utilities (connection, retry, job polling)
└── phases/                     # One file per automation phase
    ├── __init__.py             # Phase registry
    ├── validate_inputs.py
    ├── svm_rename.py
    ├── intercluster_lifs.py
    ├── cluster_peering.py
    ├── svm_peering.py
    ├── iscsi.py
    ├── advanced_settings.py
    ├── mediator.py
    └── e2e_validation.py
```

---

## Prerequisites

- **Python 3.10+**
- Network access to all ONTAP cluster management IPs and the mediator host
- ONTAP clusters running 9.12.1 or later (SnapMirror Active Sync with AFD support)
- Mediator server installed and running
- Mediator CA certificate copied to the local machine (see `mediator.certificate_path` in config)
- Admin credentials for all clusters and the mediator

---

## Installation

```bash
pip install -r requirements.txt
```

Dependencies:

| Package | Version |
|---------|---------|
| `netapp-ontap` | 9.18.1.0 |
| `pydantic` | >=2.0, <3.0 |
| `PyYAML` | >=6.0, <7.0 |

---

## Configuration (YAML Schema)

All input comes from a YAML file. No values are hardcoded. Below is the annotated schema:

```yaml
# Setup type: "2-site" or "3-site"
setup_type: ""

sites:
  siteA:
    cluster_ip: ""                # Management LIF IP of the primary cluster
    username: ""                  # Admin username for the cluster
    password: ""                  # Admin password for the cluster
    svm_name: ""                  # SVM name on the primary site (not renamed)
    intercluster_lifs:            # One IP per cluster node for intercluster communication
      - ip: ""
      - ip: ""

  siteB:
    cluster_ip: ""                # Management LIF IP of the secondary cluster
    username: ""                  # Admin username for the cluster
    password: ""                  # Admin password for the cluster
    svm_name: ""                  # Desired SVM name after rename
    original_svm_name: ""         # Current SVM name before rename (omit if no rename needed)
    intercluster_lifs:            # One IP per cluster node for intercluster communication
      - ip: ""
      - ip: ""

  # Remove this section entirely for a 2-site setup
  siteC:
    cluster_ip: ""                # Management LIF IP of the tertiary cluster
    username: ""                  # Admin username for the cluster
    password: ""                  # Admin password for the cluster
    svm_name: ""                  # Desired SVM name after rename
    original_svm_name: ""         # Current SVM name before rename (omit if no rename needed)
    intercluster_lifs:            # One IP per cluster node for intercluster communication
      - ip: ""
      - ip: ""

mediator:
  ip: ""                          # IP address of the ONTAP Mediator host
  username: ""                    # OS-level username on the mediator (e.g. root)
  password: ""                    # OS-level password on the mediator
  ontap_username: ""              # Mediator application username (e.g. mediatoradmin)
  ontap_password: ""              # Mediator application password
  certificate_path: ""            # Local path to the mediator CA certificate file (.crt)

validation:
  test_volume_name: ""            # Name for the temporary test FlexVol (default: test_vol_afd)
  test_cg_name: ""                # Name for the temporary test Consistency Group (default: test_cg_afd)
  afd_policy_name: ""             # SnapMirror policy name (default: AutomatedFailOver)
```

### Schema Validation

The YAML is validated at load time using Pydantic models. Key validation rules:

- `setup_type` must be exactly `"2-site"` or `"3-site"`
- If `setup_type` is `"3-site"`, `sites.siteC` is required
- All IPs, credentials, and paths must be non-empty strings
- `intercluster_lifs` must contain at least one entry per site

---

## Usage

### Run all phases

```bash
python3 ontap_setup.py -c config.yaml
# or equivalently:
python3 -m ontap_setup -c config.yaml
```

### Run all phases with debug logging

```bash
python3 ontap_setup.py -c config.yaml -l DEBUG
```

### Run a single phase

```bash
python3 ontap_setup.py -c config.yaml --phase svm_rename
```

### Skip the E2E validation

```bash
python3 ontap_setup.py -c config.yaml --skip-validation
```

### CLI Reference

| Argument | Short | Description | Default |
|----------|-------|-------------|---------|
| `--config` | `-c` | Path to YAML configuration file | (required) |
| `--log-level` | `-l` | `DEBUG`, `INFO`, `WARNING`, `ERROR` | `INFO` |
| `--phase` | | Run only a specific phase | (run all) |
| `--skip-validation` | | Skip the `e2e_validation` phase | false |

### Available phases

| Phase name | Description |
|------------|-------------|
| `validate_inputs` | Ping checks, API connectivity, cert file validation |
| `svm_rename` | Rename SVMs on secondary/tertiary sites |
| `intercluster_lifs` | Delete data6 LIFs, create intercluster LIFs |
| `cluster_peering` | Bilateral cluster peering (SiteA↔SiteB, SiteA↔SiteC) |
| `svm_peering` | SVM peering with auto-accept on remote side |
| `iscsi` | Enable iSCSI service, create SAN data LIFs |
| `advanced_settings` | Disable SMBv1, enable HTTP |
| `mediator` | Add ONTAP Mediator with CA certificate |
| `e2e_validation` | Full AFD validation cycle with cleanup |

---

## Phases

### Input Validation

Runs pre-flight checks before any cluster modification:

1. **Cluster reachability** — ICMP ping to each `cluster_ip`
2. **Intercluster LIF isolation** — Verifies IC LIF IPs are NOT reachable from the management host
3. **Mediator reachability** — ICMP ping to mediator IP
4. **API connectivity** — `GET /api/cluster` to each cluster
5. **Certificate check** — Verifies `mediator.certificate_path` exists locally

### SVM Rename

Renames SVMs on SiteB and SiteC from `original_svm_name` to `svm_name`. Skips if the target name already exists.

### Intercluster LIF Configuration

1. Discovers cluster nodes
2. Finds and deletes `data6` LIFs (IPv4 only, IPv6 filtered)
3. Creates intercluster LIFs using the IPs from config, one per node
4. Verifies via `services=intercluster_core` filter

### Cluster Peering

Creates bilateral cluster peering with a shared passphrase:
- POST on SiteA with remote SiteB IPs
- POST on SiteB with remote SiteA IPs
- Polls until `status.state == "available"`

### SVM Peering

Creates SVM peer from SiteA and accepts on the remote side:
- POST on SiteA with `applications: ["snapmirror"]`
- PATCH on SiteB/C to accept (`state: "peered"`)

### iSCSI Configuration

1. Creates iSCSI service on each SVM
2. Repurposes data6 LIFs as iSCSI LIFs, or creates new iSCSI LIFs from existing data LIFs
3. Uses `default-data-iscsi` service policy

### Advanced Settings

- **Disable SMBv1**: Uses `/api/private/cli/vserver/cifs/options` to set `smb1_enabled: false`
- **Enable HTTP**: PATCHes `/api/cluster/web` with `http_enabled: true`

### Mediator Configuration

POSTs to `/api/cluster/mediators` with the CA certificate content, mediator credentials, and peer cluster name. Polls the resulting job and verifies `reachable=True`.

### End-to-End Validation

Performs a full AFD lifecycle test:

1. Create a 100MB FlexVolume
2. Create a Consistency Group containing the volume
3. Protect the CG with `AutomatedFailOver` policy
4. Wait for `in_sync` state
5. Verify AFD failover readiness (`state=in_sync, healthy=True`)
6. Verify mediator connectivity (`reachable=True, peer=connected`)
7. Clean up all test resources on both sites

---

## Troubleshooting

### Common Issues

| Issue | Solution |
|-------|----------|
| `Input validation failed` | Check network connectivity; verify all cluster IPs, mediator IP, and certificate path |
| `SVM not found for rename` | Verify `original_svm_name` matches the current SVM name on the target cluster |
| `Intercluster LIF creation failed` | Ensure intercluster LIF IPs are in the correct subnet and not already in use |
| `Cluster peer unavailable` | Wait a few seconds and re-run; peering can take time to initialize |
| `SMBv1 still enabled` | The private CLI API is used; ensure the user has admin privileges |
| `Mediator certificate incorrect` | Copy the CA cert from the mediator host: `scp root@<mediator>:/opt/netapp/lib/ontap_mediator/ontap_mediator/server_config/ontap_mediator_server.crt .` |
| `SAN LIFs not present` | Re-run the `iscsi` phase — iSCSI data LIFs are required for AFD |

### Re-running Failed Phases

If a phase fails, fix the issue and re-run only that phase:

```bash
python3 ontap_setup.py -c config.yaml --phase cluster_peering
```

All phases are idempotent — already-completed steps will be skipped.

### Debug Logging

Use `-l DEBUG` to see full API request/response details:

```bash
python3 ontap_setup.py -c config.yaml -l DEBUG --phase mediator
```

---

## Design Decisions

- **Modular package**: Code is organized into `ontap_setup/` with separate files for config, helpers, and each phase. The root `ontap_setup.py` remains as a backward-compatible entry point.
- **Idempotency**: Every phase checks current state before modifying. Re-running is always safe.
- **Phase registry**: Phases are registered as `(name, function)` tuples in `PHASE_REGISTRY` (see `ontap_setup/phases/__init__.py`). Adding a new phase means creating a file in `phases/` and adding one entry to the registry.
- **Error handling**: API calls retry up to 3 times with exponential backoff for transient errors (HTTP 429, 503). All errors are logged with full context.
- **Job polling**: Async operations poll `GET /api/cluster/jobs/{uuid}` every 5 seconds with a 300-second timeout.
- **No hardcoded values**: All IPs, credentials, SVM names, and configuration come from `config.yaml`.
- **Bilateral peering**: Cluster and SVM peering is initiated from both sides for reliability.
- **AFD validation**: The E2E validation verifies the full AFD lifecycle without manual failover (which is mediator-managed for AFD).
