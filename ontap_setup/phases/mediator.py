"""Phase: ONTAP Mediator configuration."""

from __future__ import annotations

import time

import requests

from netapp_ontap.resources import Mediator

from ..config import SetupConfig
from ..helpers import LOG, get_cluster_name, make_connection, set_connection, wait_for_job


def configure_mediator(cfg: SetupConfig) -> None:
    """Add ONTAP Mediator between SiteA and SiteB."""
    LOG.info("=== Mediator Configuration ===")

    conn_a = make_connection(cfg.sites.siteA)
    conn_b = make_connection(cfg.sites.siteB)
    cluster_name_b = get_cluster_name(conn_b)
    set_connection(conn_a)

    existing = list(Mediator.get_collection())
    if existing:
        for med in existing:
            med.get()
            LOG.info(
                "Mediator already configured — uuid=%s, ip=%s, reachable=%s",
                med.uuid,
                getattr(med, "ip_address", "?"),
                getattr(med, "reachable", "?"),
            )
        LOG.info("Skipping mediator add (already present)")
        return

    cert_path = cfg.mediator.certificate_path
    LOG.info("Reading mediator certificate from %s", cert_path)
    with open(cert_path, "r") as f:
        cert_content = f.read()

    LOG.info(
        "Adding mediator ip=%s for peer_cluster=%s",
        cfg.mediator.ip, cluster_name_b,
    )
    post_body = {
        "ip_address": cfg.mediator.ip,
        "peer_cluster": {"name": cluster_name_b},
        "user": cfg.mediator.ontap_username,
        "password": cfg.mediator.ontap_password,
        "ca_certificate": cert_content,
    }
    resp = requests.post(
        f"https://{cfg.sites.siteA.cluster_ip}/api/cluster/mediators",
        json=post_body,
        auth=(cfg.sites.siteA.username, cfg.sites.siteA.password),
        verify=False,
        timeout=30,
    )

    if resp.status_code in (200, 202):
        resp_json = resp.json()
        if "job" in resp_json:
            job_uuid = resp_json["job"]["uuid"]
            LOG.info("Mediator add job: %s", job_uuid)
            wait_for_job(job_uuid, timeout=300)
        else:
            LOG.info("Mediator POST completed (no job returned)")
            time.sleep(10)
    else:
        raise RuntimeError(
            f"Mediator POST failed: HTTP {resp.status_code} — {resp.text}"
        )

    set_connection(conn_a)
    mediators = list(Mediator.get_collection())
    if mediators:
        med = mediators[0]
        med.get()
        reachable = getattr(med, "reachable", False)
        peer_conn = getattr(med, "peer_mediator_connectivity", "unknown")
        LOG.info(
            "Mediator verified — reachable=%s, peer_connectivity=%s",
            reachable, peer_conn,
        )
        if not reachable:
            LOG.warning("Mediator is not reachable — check network connectivity")
    else:
        LOG.warning("No mediator found after add — verify manually")

    LOG.info("=== Mediator Configuration complete ===")
