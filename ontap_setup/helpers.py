"""Shared helper utilities for ONTAP REST API operations."""

from __future__ import annotations

import logging
import subprocess
import time
from typing import Any

from netapp_ontap import HostConnection, config as ontap_config
from netapp_ontap.error import NetAppRestError
from netapp_ontap.resources import Cluster, Job, Node

from .config import SetupConfig, SiteConfig

LOG = logging.getLogger("ontap_setup")

MAX_RETRIES = 3
RETRY_BACKOFF = 2
JOB_POLL_INTERVAL = 5
JOB_TIMEOUT = 300


def ping(ip: str, expect_reachable: bool = True) -> bool:
    """ICMP ping. Returns True if outcome matches expectation."""
    result = subprocess.run(
        ["ping", "-c", "1", "-W", "2", ip],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    reachable = result.returncode == 0
    if expect_reachable:
        return reachable
    return not reachable


def set_connection(conn: HostConnection) -> None:
    """Set the global ONTAP connection."""
    ontap_config.CONNECTION = conn


def make_connection(site: SiteConfig) -> HostConnection:
    """Create a HostConnection for the given site."""
    return HostConnection(
        site.cluster_ip,
        username=site.username,
        password=site.password,
        verify=False,
    )


def wait_for_job(job_uuid: str, timeout: int = JOB_TIMEOUT) -> dict:
    """Poll a job until it reaches a terminal state."""
    start = time.time()
    while time.time() - start < timeout:
        job = Job(uuid=job_uuid)
        job.get()
        state = job.state
        LOG.debug("Job %s state: %s", job_uuid, state)
        if state == "success":
            LOG.info("Job %s completed successfully", job_uuid)
            return {"state": state, "message": getattr(job, "message", "")}
        if state == "failure":
            msg = getattr(job, "message", "unknown error")
            raise RuntimeError(f"Job {job_uuid} failed: {msg}")
        time.sleep(JOB_POLL_INTERVAL)
    raise TimeoutError(f"Job {job_uuid} did not complete within {timeout}s")


def api_call_with_retry(func: Any, *args: Any, **kwargs: Any) -> Any:
    """Execute an API call with retry and exponential backoff."""
    last_exc = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            return func(*args, **kwargs)
        except NetAppRestError as exc:
            last_exc = exc
            status = getattr(exc, "status_code", None)
            LOG.warning(
                "API call attempt %d/%d failed (HTTP %s): %s",
                attempt, MAX_RETRIES, status, exc,
            )
            if status in (429, 503) and attempt < MAX_RETRIES:
                wait = RETRY_BACKOFF ** attempt
                LOG.info("Retrying in %ds...", wait)
                time.sleep(wait)
            else:
                raise
    raise last_exc  # type: ignore[misc]


def get_cluster_name(conn: HostConnection) -> str:
    """Return the cluster name for the given connection."""
    set_connection(conn)
    cluster = Cluster()
    cluster.get()
    return cluster.name


def get_cluster_nodes(conn: HostConnection) -> list[str]:
    """Return sorted list of node names for the cluster."""
    set_connection(conn)
    nodes = list(Node.get_collection(fields="name"))
    names = []
    for n in nodes:
        n.get(fields="name")
        names.append(n.name)
    return sorted(names)


def get_active_sites(cfg: SetupConfig) -> list[tuple[str, SiteConfig]]:
    """Return list of (label, site_config) for all active sites."""
    sites: list[tuple[str, SiteConfig]] = [
        ("siteA", cfg.sites.siteA),
        ("siteB", cfg.sites.siteB),
    ]
    if cfg.setup_type == "3-site" and cfg.sites.siteC:
        sites.append(("siteC", cfg.sites.siteC))
    return sites
