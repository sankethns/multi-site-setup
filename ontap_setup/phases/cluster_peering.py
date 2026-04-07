"""Phase: Cluster peering between sites."""

from __future__ import annotations

import time

from netapp_ontap import HostConnection
from netapp_ontap.resources import ClusterPeer

from ..config import SetupConfig, SiteConfig
from ..helpers import (
    LOG,
    api_call_with_retry,
    get_cluster_name,
    make_connection,
    set_connection,
)


def _check_peer_exists(conn: HostConnection, remote_cluster_name: str) -> bool:
    """Check if a cluster peer already exists with the given remote cluster."""
    set_connection(conn)
    existing = list(ClusterPeer.get_collection())
    for peer in existing:
        peer.get(fields="name,remote.name,status.state")
        r_name = None
        if hasattr(peer, "remote") and hasattr(peer.remote, "name"):
            r_name = peer.remote.name
        if hasattr(peer, "name"):
            r_name = r_name or peer.name
        if r_name and remote_cluster_name in r_name:
            return True
    return False


def configure_cluster_peering(cfg: SetupConfig) -> None:
    """Create cluster peering between SiteA<->SiteB (and SiteA<->SiteC for 3-site)."""
    LOG.info("=== Cluster Peering ===")

    conn_a = make_connection(cfg.sites.siteA)
    cluster_name_a = get_cluster_name(conn_a)
    local_ips = [lif.ip for lif in cfg.sites.siteA.intercluster_lifs]

    peering_pairs: list[tuple[str, SiteConfig, HostConnection, str]] = []

    conn_b = make_connection(cfg.sites.siteB)
    cluster_name_b = get_cluster_name(conn_b)
    peering_pairs.append(("SiteA<->SiteB", cfg.sites.siteB, conn_b, cluster_name_b))

    if cfg.setup_type == "3-site" and cfg.sites.siteC:
        conn_c = make_connection(cfg.sites.siteC)
        cluster_name_c = get_cluster_name(conn_c)
        peering_pairs.append(("SiteA<->SiteC", cfg.sites.siteC, conn_c, cluster_name_c))

    for pair_label, remote_site, remote_conn, remote_cluster_name in peering_pairs:
        if _check_peer_exists(conn_a, remote_cluster_name):
            set_connection(conn_a)
            peers = list(ClusterPeer.get_collection())
            for p in peers:
                p.get(fields="name,status.state")
                state = p.status.state if hasattr(p, "status") and hasattr(p.status, "state") else "?"
                if remote_cluster_name in (getattr(p, "name", "") or ""):
                    if state == "available":
                        LOG.info(
                            "%s: Cluster peer already exists and available — skipping",
                            pair_label,
                        )
                        break
                    else:
                        LOG.info(
                            "%s: Peer exists but state=%s — will attempt to fix",
                            pair_label, state,
                        )
            else:
                LOG.info(
                    "%s: Cluster peer record exists — skipping creation",
                    pair_label,
                )
                continue
            if state == "available":
                continue

        passphrase = f"ontap_setup_{int(time.time())}"
        remote_ips = [lif.ip for lif in remote_site.intercluster_lifs]

        LOG.info(
            "%s: Creating cluster peer on SiteA with remote IPs %s",
            pair_label, remote_ips,
        )
        set_connection(conn_a)
        peer_a = ClusterPeer.from_dict({
            "remote": {"ip_addresses": remote_ips},
            "authentication": {"passphrase": passphrase},
        })
        api_call_with_retry(peer_a.post, poll=True, poll_timeout=120)

        LOG.info(
            "%s: Creating cluster peer on remote site with SiteA IPs %s",
            pair_label, local_ips,
        )
        set_connection(remote_conn)
        peer_b = ClusterPeer.from_dict({
            "remote": {"ip_addresses": local_ips},
            "authentication": {"passphrase": passphrase},
        })
        api_call_with_retry(peer_b.post, poll=True, poll_timeout=120)

        LOG.info("%s: Cluster peer creation initiated on both sides", pair_label)

        LOG.info("%s: Waiting for peering to become available...", pair_label)
        for attempt in range(12):
            time.sleep(5)
            set_connection(conn_a)
            peers = list(ClusterPeer.get_collection())
            for p in peers:
                p.get(fields="name,status.state")
                name = getattr(p, "name", "")
                state = p.status.state if hasattr(p, "status") and hasattr(p.status, "state") else "?"
                if remote_cluster_name in (name or ""):
                    if state == "available":
                        LOG.info("%s: Cluster peer verified as 'available'", pair_label)
                        break
            else:
                continue
            break
        else:
            LOG.warning(
                "%s: Could not verify peer state 'available' after 60s — "
                "check manually",
                pair_label,
            )

    LOG.info("=== Cluster Peering complete ===")
