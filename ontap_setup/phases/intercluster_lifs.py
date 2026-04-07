"""Phase: Intercluster LIF discovery and creation."""

from __future__ import annotations

from typing import Any

from netapp_ontap.resources import IpInterface

from ..config import SetupConfig
from ..helpers import (
    LOG,
    api_call_with_retry,
    get_active_sites,
    get_cluster_nodes,
    make_connection,
    set_connection,
)


def configure_intercluster_lifs(cfg: SetupConfig) -> None:
    """Delete data6 LIFs and create intercluster LIFs on each site."""
    LOG.info("=== Intercluster LIF Configuration ===")
    active_sites = get_active_sites(cfg)

    for label, site in active_sites:
        conn = make_connection(site)
        set_connection(conn)

        target_ips = {lif.ip for lif in site.intercluster_lifs}
        existing_ic = list(
            IpInterface.get_collection(services="intercluster_core", fields="ip.address")
        )
        existing_ic_ips = set()
        for iface in existing_ic:
            iface.get(fields="ip.address")
            if hasattr(iface, "ip") and hasattr(iface.ip, "address"):
                existing_ic_ips.add(iface.ip.address)

        if target_ips.issubset(existing_ic_ips):
            LOG.info(
                "%s: Intercluster LIFs already exist with IPs %s — skipping",
                label, target_ips,
            )
            continue

        cluster_nodes = get_cluster_nodes(conn)
        LOG.info("%s: Cluster nodes: %s", label, cluster_nodes)

        set_connection(conn)
        data6_lifs = list(IpInterface.get_collection(name="*data6*"))
        lif_details = []
        for lif in data6_lifs:
            lif.get(fields="ip.address,ip.netmask,location.home_node.name,location.home_port.name,name")
            lif_details.append(lif)

        LOG.info("%s: Found %d data6 LIF(s) to delete", label, len(lif_details))

        ipv4_lifs = []
        ipv6_lifs = []
        for lif in lif_details:
            ip_addr = getattr(lif.ip, "address", "") if hasattr(lif, "ip") else ""
            if ":" in ip_addr:
                ipv6_lifs.append(lif)
            else:
                ipv4_lifs.append(lif)

        node_ports: list[tuple[str | None, str | None, str | None]] = []
        for lif in ipv4_lifs:
            node_name = None
            port_name = None
            netmask = None
            if hasattr(lif, "location"):
                loc = lif.location
                if hasattr(loc, "home_node") and hasattr(loc.home_node, "name"):
                    node_name = loc.home_node.name
                if hasattr(loc, "home_port") and hasattr(loc.home_port, "name"):
                    port_name = loc.home_port.name
            if hasattr(lif, "ip") and hasattr(lif.ip, "netmask"):
                netmask = str(lif.ip.netmask)
            node_ports.append((node_name, port_name, netmask))

        for lif in lif_details:
            ip_addr = getattr(lif.ip, "address", "?") if hasattr(lif, "ip") else "?"
            node_name = None
            port_name = None
            if hasattr(lif, "location"):
                if hasattr(lif.location, "home_node") and hasattr(lif.location.home_node, "name"):
                    node_name = lif.location.home_node.name
                if hasattr(lif.location, "home_port") and hasattr(lif.location.home_port, "name"):
                    port_name = lif.location.home_port.name
            LOG.info(
                "%s: Deleting data6 LIF '%s' (ip=%s, node=%s, port=%s)",
                label, lif.name, ip_addr, node_name, port_name,
            )
            api_call_with_retry(lif.delete)

        set_connection(conn)
        for idx, lif_cfg in enumerate(site.intercluster_lifs):
            node_name = None
            port_name = None
            netmask = None

            if idx < len(node_ports):
                node_name, port_name, netmask = node_ports[idx]

            if not node_name and idx < len(cluster_nodes):
                node_name = cluster_nodes[idx]

            if not netmask:
                netmask = "255.255.255.0"

            lif_name = f"intercluster{idx + 1}"
            body: dict[str, Any] = {
                "name": lif_name,
                "ip": {"address": lif_cfg.ip, "netmask": netmask},
                "service_policy": {"name": "default-intercluster"},
                "ipspace": {"name": "Default"},
            }

            if node_name:
                body["location"] = {"home_node": {"name": node_name}}
                if port_name:
                    body["location"]["home_port"] = {"name": port_name}

            LOG.info(
                "%s: Creating intercluster LIF '%s' ip=%s on node=%s",
                label, lif_name, lif_cfg.ip, node_name or "auto",
            )
            iface = IpInterface.from_dict(body)
            api_call_with_retry(iface.post, poll=True, poll_timeout=60)

        set_connection(conn)
        verify_lifs = list(
            IpInterface.get_collection(services="intercluster_core", fields="ip.address")
        )
        verify_ips = set()
        for v in verify_lifs:
            v.get(fields="ip.address")
            if hasattr(v, "ip") and hasattr(v.ip, "address"):
                verify_ips.add(v.ip.address)
        if not target_ips.issubset(verify_ips):
            missing = target_ips - verify_ips
            raise RuntimeError(
                f"{label}: Intercluster LIF verification failed — "
                f"missing IPs: {missing}"
            )
        LOG.info("%s: Intercluster LIFs verified: %s", label, target_ips)

    LOG.info("=== Intercluster LIF Configuration complete ===")
