"""Phase: iSCSI service and LIF configuration."""

from __future__ import annotations

from typing import Any

from netapp_ontap.resources import IpInterface, IscsiService

from ..config import SetupConfig
from ..helpers import (
    LOG,
    api_call_with_retry,
    get_active_sites,
    get_cluster_nodes,
    make_connection,
    set_connection,
)


def configure_iscsi(cfg: SetupConfig) -> None:
    """Enable iSCSI service and create iSCSI data LIFs on each site."""
    LOG.info("=== iSCSI Configuration ===")
    active_sites = get_active_sites(cfg)

    for label, site in active_sites:
        conn = make_connection(site)
        set_connection(conn)

        existing = list(IscsiService.get_collection(**{"svm.name": site.svm_name}))
        if existing:
            LOG.info("%s: iSCSI service already exists on '%s' — skipping creation", label, site.svm_name)
        else:
            LOG.info("%s: Enabling iSCSI service on '%s'", label, site.svm_name)
            iscsi = IscsiService.from_dict({
                "svm": {"name": site.svm_name},
                "enabled": True,
            })
            api_call_with_retry(iscsi.post, poll=True, poll_timeout=60)

        set_connection(conn)
        iscsi_lifs = list(IpInterface.get_collection(
            **{"svm.name": site.svm_name, "service_policy.name": "default-data-iscsi"},
        ))
        if iscsi_lifs:
            LOG.info("%s: iSCSI LIFs already exist — skipping creation", label)
            continue

        set_connection(conn)
        data6_lifs = list(IpInterface.get_collection(
            name="*data6*",
            **{"svm.name": site.svm_name},
        ))

        if data6_lifs:
            node_port_info = []
            for lif in data6_lifs:
                lif.get(fields="ip.address,ip.netmask,location.home_node.name,location.home_port.name,name")
                ip_addr = getattr(lif.ip, "address", "") if hasattr(lif, "ip") else ""
                if ":" in ip_addr:
                    continue
                node_name = None
                port_name = None
                netmask = None
                if hasattr(lif, "location"):
                    if hasattr(lif.location, "home_node") and hasattr(lif.location.home_node, "name"):
                        node_name = lif.location.home_node.name
                    if hasattr(lif.location, "home_port") and hasattr(lif.location.home_port, "name"):
                        port_name = lif.location.home_port.name
                if hasattr(lif, "ip") and hasattr(lif.ip, "netmask"):
                    netmask = str(lif.ip.netmask)
                node_port_info.append((ip_addr, netmask, node_name, port_name))
                LOG.info(
                    "%s: Deleting data6 LIF '%s' (ip=%s) for iSCSI repurpose",
                    label, lif.name, ip_addr,
                )
                api_call_with_retry(lif.delete)
        else:
            LOG.info(
                "%s: No data6 LIFs available — creating iSCSI LIFs on each node "
                "using existing data LIF IPs",
                label,
            )
            cluster_nodes = get_cluster_nodes(conn)
            set_connection(conn)
            node_port_info = []
            for node_name in cluster_nodes:
                data_lifs = list(IpInterface.get_collection(
                    **{
                        "svm.name": site.svm_name,
                        "location.home_node.name": node_name,
                        "service_policy.name": "default-data-files",
                    },
                    fields="ip.address,ip.netmask,location.home_port.name",
                ))
                for dl in data_lifs:
                    dl.get(fields="ip.address,ip.netmask,location.home_port.name,name")
                    ip_addr = getattr(dl.ip, "address", "") if hasattr(dl, "ip") else ""
                    if ":" in ip_addr:
                        continue
                    netmask = str(dl.ip.netmask) if hasattr(dl.ip, "netmask") else "255.255.255.0"
                    port_name = None
                    if hasattr(dl, "location") and hasattr(dl.location, "home_port") and hasattr(dl.location.home_port, "name"):
                        port_name = dl.location.home_port.name
                    LOG.info(
                        "%s: Deleting data LIF '%s' (ip=%s) on node %s for iSCSI",
                        label, dl.name, ip_addr, node_name,
                    )
                    api_call_with_retry(dl.delete)
                    node_port_info.append((ip_addr, netmask, node_name, port_name))
                    break

        set_connection(conn)
        for idx, (ip_addr, netmask, node_name, port_name) in enumerate(node_port_info):
            if not ip_addr:
                continue
            lif_name = f"iscsi_lif{idx + 1}"
            body: dict[str, Any] = {
                "name": lif_name,
                "ip": {"address": ip_addr, "netmask": netmask or "255.255.255.0"},
                "svm": {"name": site.svm_name},
                "service_policy": {"name": "default-data-iscsi"},
                "scope": "svm",
            }
            if node_name:
                body["location"] = {"home_node": {"name": node_name}}
                if port_name:
                    body["location"]["home_port"] = {"name": port_name}

            LOG.info(
                "%s: Creating iSCSI LIF '%s' ip=%s on node=%s",
                label, lif_name, ip_addr, node_name or "auto",
            )
            iface = IpInterface.from_dict(body)
            api_call_with_retry(iface.post, poll=True, poll_timeout=60)

        set_connection(conn)
        svc_list = list(IscsiService.get_collection(**{"svm.name": site.svm_name}))
        if svc_list:
            svc_list[0].get()
            enabled = getattr(svc_list[0], "enabled", False)
            LOG.info("%s: iSCSI service enabled=%s", label, enabled)
        else:
            LOG.warning("%s: Could not verify iSCSI service", label)

    LOG.info("=== iSCSI Configuration complete ===")
