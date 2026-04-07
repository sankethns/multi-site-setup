"""Phase: Advanced settings (SMBv1 disable, HTTP enable)."""

from __future__ import annotations

import requests

from netapp_ontap.error import NetAppRestError

from ..config import SetupConfig
from ..helpers import LOG, api_call_with_retry, get_active_sites, make_connection, set_connection


def configure_advanced_settings(cfg: SetupConfig) -> None:
    """Disable SMBv1 on each SVM and enable HTTP on each cluster."""
    LOG.info("=== Advanced Settings ===")
    active_sites = get_active_sites(cfg)

    for label, site in active_sites:
        conn = make_connection(site)
        set_connection(conn)

        _disable_smbv1(label, site.cluster_ip, site.svm_name, site.username, site.password)
        _enable_http(label, conn, site.cluster_ip, site.username, site.password)

    LOG.info("=== Advanced Settings complete ===")


def _disable_smbv1(
    label: str, cluster_ip: str, svm_name: str, username: str, password: str,
) -> None:
    """Disable SMBv1 via private CLI passthrough API."""
    LOG.info("%s: Checking SMBv1 status on SVM '%s'", label, svm_name)
    try:
        check_resp = requests.get(
            f"https://{cluster_ip}/api/private/cli/vserver/cifs/options",
            params={"vserver": svm_name, "fields": "smb1-enabled"},
            auth=(username, password),
            verify=False,
            timeout=30,
        )
        if check_resp.status_code == 200:
            records = check_resp.json().get("records", [])
            if records and records[0].get("smb1_enabled", True):
                LOG.info("%s: Disabling SMBv1 on SVM '%s'", label, svm_name)
                patch_resp = requests.patch(
                    f"https://{cluster_ip}/api/private/cli/vserver/cifs/options",
                    params={"vserver": svm_name},
                    json={"smb1_enabled": False},
                    auth=(username, password),
                    verify=False,
                    timeout=30,
                )
                if patch_resp.status_code in (200, 202):
                    LOG.info("%s: SMBv1 disabled", label)
                else:
                    LOG.warning(
                        "%s: SMBv1 disable returned HTTP %s: %s",
                        label, patch_resp.status_code, patch_resp.text,
                    )
            else:
                LOG.info("%s: SMBv1 already disabled on SVM '%s'", label, svm_name)
        else:
            LOG.info(
                "%s: No CIFS service on SVM '%s' — skipping SMBv1 disable (HTTP %s)",
                label, svm_name, check_resp.status_code,
            )
    except Exception as exc:
        LOG.warning("%s: Could not check/disable SMBv1: %s", label, exc)


def _enable_http(
    label: str, conn, cluster_ip: str, username: str, password: str,
) -> None:
    """Enable HTTP on cluster web services."""
    set_connection(conn)
    LOG.info("%s: Enabling HTTP on cluster web services", label)
    try:
        from netapp_ontap.resources import Web
        web = Web()
        web.get()
        if getattr(web, "http_enabled", False):
            LOG.info("%s: HTTP already enabled", label)
        else:
            web.http_enabled = True
            api_call_with_retry(web.patch, poll=True, poll_timeout=60)
            LOG.info("%s: HTTP enabled", label)
    except (ImportError, NetAppRestError) as exc:
        LOG.warning(
            "%s: Could not configure web services via resource class, "
            "falling back to raw API: %s", label, exc,
        )
        try:
            resp = requests.patch(
                f"https://{cluster_ip}/api/cluster/web",
                json={"http_enabled": True},
                auth=(username, password),
                verify=False,
                timeout=30,
            )
            LOG.info("%s: HTTP enable via raw API — status %s", label, resp.status_code)
        except Exception as raw_exc:
            LOG.warning("%s: HTTP enable fallback also failed: %s", label, raw_exc)
