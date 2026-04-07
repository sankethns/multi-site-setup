"""Phase: SVM rename on secondary sites."""

from __future__ import annotations

from netapp_ontap.resources import Svm

from ..config import SetupConfig, SiteConfig
from ..helpers import LOG, api_call_with_retry, make_connection, set_connection


def configure_svm_rename(cfg: SetupConfig) -> None:
    """Rename SVMs on SiteB (and SiteC for 3-site) from original to target name."""
    LOG.info("=== SVM Rename ===")
    sites_to_rename: list[tuple[str, SiteConfig]] = []

    site_b = cfg.sites.siteB
    if site_b.original_svm_name and site_b.original_svm_name != site_b.svm_name:
        sites_to_rename.append(("siteB", site_b))

    if cfg.setup_type == "3-site" and cfg.sites.siteC:
        site_c = cfg.sites.siteC
        if site_c.original_svm_name and site_c.original_svm_name != site_c.svm_name:
            sites_to_rename.append(("siteC", site_c))

    if not sites_to_rename:
        LOG.info("No SVM renames needed")
        return

    for label, site in sites_to_rename:
        conn = make_connection(site)
        set_connection(conn)

        existing = list(Svm.get_collection(name=site.svm_name))
        if existing:
            LOG.info(
                "%s: SVM '%s' already exists — skipping rename", label, site.svm_name
            )
            continue

        svms = list(Svm.get_collection(name=site.original_svm_name))
        if not svms:
            raise RuntimeError(
                f"{label}: SVM '{site.original_svm_name}' not found for rename"
            )

        svm = svms[0]
        svm.get()
        LOG.info(
            "%s: Renaming SVM '%s' -> '%s' (uuid=%s)",
            label, site.original_svm_name, site.svm_name, svm.uuid,
        )

        svm.name = site.svm_name
        response = api_call_with_retry(svm.patch, poll=True, poll_timeout=120)
        LOG.debug("SVM rename response: %s", response)

        verify = list(Svm.get_collection(name=site.svm_name))
        if not verify:
            raise RuntimeError(
                f"{label}: SVM rename verification failed — "
                f"'{site.svm_name}' not found after rename"
            )
        LOG.info("%s: SVM rename verified — '%s' exists", label, site.svm_name)

    LOG.info("=== SVM Rename complete ===")
