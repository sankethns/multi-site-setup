"""Phase: Pre-flight input validation."""

from __future__ import annotations

import os

from netapp_ontap.resources import Cluster

from ..config import SetupConfig
from ..helpers import LOG, get_active_sites, make_connection, ping, set_connection


def validate_inputs(cfg: SetupConfig) -> None:
    """Pre-flight checks before any cluster configuration."""
    LOG.info("=== Input Validation ===")
    errors: list[str] = []
    active_sites = get_active_sites(cfg)

    for label, site in active_sites:
        LOG.info("Pinging %s cluster at %s ...", label, site.cluster_ip)
        if not ping(site.cluster_ip, expect_reachable=True):
            errors.append(f"{label} cluster {site.cluster_ip} is not reachable")
        else:
            LOG.info("  %s cluster reachable", label)

    for label, site in active_sites:
        for lif in site.intercluster_lifs:
            LOG.info("Checking IC LIF %s (%s) is NOT reachable ...", lif.ip, label)
            if not ping(lif.ip, expect_reachable=False):
                errors.append(
                    f"{label} intercluster LIF {lif.ip} responded to ping "
                    "(should be unreachable from management host)"
                )
            else:
                LOG.info("  IC LIF %s correctly unreachable", lif.ip)

    LOG.info("Pinging mediator at %s ...", cfg.mediator.ip)
    if not ping(cfg.mediator.ip, expect_reachable=True):
        errors.append(f"Mediator {cfg.mediator.ip} is not reachable")
    else:
        LOG.info("  Mediator reachable")

    for label, site in active_sites:
        LOG.info("Testing API connectivity to %s ...", label)
        try:
            conn = make_connection(site)
            set_connection(conn)
            cluster = Cluster()
            cluster.get()
            LOG.info("  %s API OK — cluster name: %s", label, cluster.name)
        except Exception as exc:
            errors.append(f"{label} API connectivity failed: {exc}")

    LOG.info("Checking mediator certificate at %s ...", cfg.mediator.certificate_path)
    if not os.path.isfile(cfg.mediator.certificate_path):
        errors.append(
            f"Mediator certificate not found: {cfg.mediator.certificate_path}"
        )
    else:
        LOG.info("  Certificate file exists")

    if errors:
        for e in errors:
            LOG.error("VALIDATION FAILURE: %s", e)
        raise SystemExit("Input validation failed — aborting.")

    LOG.info("=== All input validations passed ===")
