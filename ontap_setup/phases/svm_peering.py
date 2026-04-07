"""Phase: SVM peering between sites."""

from __future__ import annotations

import time

from netapp_ontap.resources import SvmPeer

from ..config import SetupConfig
from ..helpers import (
    LOG,
    api_call_with_retry,
    get_cluster_name,
    make_connection,
    set_connection,
)


def configure_svm_peering(cfg: SetupConfig) -> None:
    """Create SVM peering between SiteA and SiteB/SiteC SVMs."""
    LOG.info("=== SVM Peering ===")

    conn_a = make_connection(cfg.sites.siteA)
    cluster_name_a = get_cluster_name(conn_a)
    conn_b = make_connection(cfg.sites.siteB)
    cluster_name_b = get_cluster_name(conn_b)

    peering_jobs = [
        (
            "vs0<->vs1",
            conn_a, conn_b,
            cfg.sites.siteA.svm_name,
            cfg.sites.siteB.svm_name,
            cluster_name_a, cluster_name_b,
        )
    ]

    if cfg.setup_type == "3-site" and cfg.sites.siteC:
        conn_c = make_connection(cfg.sites.siteC)
        cluster_name_c = get_cluster_name(conn_c)
        peering_jobs.append((
            "vs0<->vs2",
            conn_a, conn_c,
            cfg.sites.siteA.svm_name,
            cfg.sites.siteC.svm_name,
            cluster_name_a, cluster_name_c,
        ))

    for pair_label, local_conn, remote_conn, local_svm, peer_svm, local_cluster, peer_cluster in peering_jobs:
        set_connection(local_conn)

        existing = list(SvmPeer.get_collection(fields="svm.name,peer.svm.name,state"))
        already_peered = False
        for sp in existing:
            sp.get(fields="svm.name,peer.svm.name,peer.cluster.name,state")
            p_svm_name = None
            if hasattr(sp, "peer") and hasattr(sp.peer, "svm") and hasattr(sp.peer.svm, "name"):
                p_svm_name = sp.peer.svm.name
            if p_svm_name == peer_svm:
                state = getattr(sp, "state", "unknown")
                if state == "peered":
                    LOG.info(
                        "%s: SVM peer already exists (state=%s) — skipping",
                        pair_label, state,
                    )
                    already_peered = True
                    break
                elif state == "initiated":
                    LOG.info(
                        "%s: SVM peer initiated but not accepted — will accept on remote",
                        pair_label,
                    )

        if already_peered:
            continue

        needs_create = True
        set_connection(local_conn)
        for sp in list(SvmPeer.get_collection(fields="peer.svm.name,state")):
            sp.get(fields="peer.svm.name,state")
            p_name = None
            if hasattr(sp, "peer") and hasattr(sp.peer, "svm") and hasattr(sp.peer.svm, "name"):
                p_name = sp.peer.svm.name
            if p_name == peer_svm:
                needs_create = False
                break

        if needs_create:
            LOG.info(
                "%s: Creating SVM peer — local=%s, peer=%s, cluster=%s",
                pair_label, local_svm, peer_svm, peer_cluster,
            )
            set_connection(local_conn)
            svm_peer = SvmPeer.from_dict({
                "svm": {"name": local_svm},
                "peer": {
                    "svm": {"name": peer_svm},
                    "cluster": {"name": peer_cluster},
                },
                "applications": ["snapmirror"],
            })
            api_call_with_retry(svm_peer.post, poll=True, poll_timeout=120)

        time.sleep(3)
        set_connection(remote_conn)
        LOG.info("%s: Checking for pending SVM peer on remote side...", pair_label)
        remote_peers = list(SvmPeer.get_collection(fields="svm.name,peer.svm.name,state"))
        for sp in remote_peers:
            sp.get(fields="svm.name,peer.svm.name,state")
            p_name = None
            if hasattr(sp, "peer") and hasattr(sp.peer, "svm") and hasattr(sp.peer.svm, "name"):
                p_name = sp.peer.svm.name
            state = getattr(sp, "state", "unknown")
            if p_name == local_svm and state in ("initiated", "pending"):
                LOG.info(
                    "%s: Accepting SVM peer on remote side (uuid=%s, state=%s)",
                    pair_label, sp.uuid, state,
                )
                sp.state = "peered"
                api_call_with_retry(sp.patch, poll=True, poll_timeout=120)
                LOG.info("%s: SVM peer accepted on remote side", pair_label)
                break

        time.sleep(3)
        set_connection(local_conn)
        verify = list(SvmPeer.get_collection(fields="svm.name,peer.svm.name,state"))
        for sp in verify:
            sp.get(fields="peer.svm.name,state")
            p_name = None
            if hasattr(sp, "peer") and hasattr(sp.peer, "svm") and hasattr(sp.peer.svm, "name"):
                p_name = sp.peer.svm.name
            if p_name == peer_svm:
                state = getattr(sp, "state", "unknown")
                LOG.info("%s: SVM peer state (local) = %s", pair_label, state)
                break

    LOG.info("=== SVM Peering complete ===")
