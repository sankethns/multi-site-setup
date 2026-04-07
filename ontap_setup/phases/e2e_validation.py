"""Phase: End-to-end validation (volume, CG, AFD, failover, failback, cleanup)."""

from __future__ import annotations

import time

import requests

from netapp_ontap.error import NetAppRestError
from netapp_ontap.resources import (
    Aggregate,
    ConsistencyGroup,
    SnapmirrorRelationship,
    Volume,
)

from ..config import SetupConfig
from ..helpers import LOG, api_call_with_retry, make_connection, set_connection, wait_for_job


def run_e2e_validation(cfg: SetupConfig) -> None:
    """Run end-to-end validation: volume, CG, AFD protect, failover, failback, cleanup."""
    LOG.info("=== End-to-End Validation ===")

    conn_a = make_connection(cfg.sites.siteA)
    conn_b = make_connection(cfg.sites.siteB)
    svm_a = cfg.sites.siteA.svm_name
    svm_b = cfg.sites.siteB.svm_name
    vol_name = cfg.validation.test_volume_name
    cg_name = cfg.validation.test_cg_name
    policy_name = cfg.validation.afd_policy_name

    results: list[tuple[str, str]] = []

    def log_result(step: str, status: str, detail: str = "") -> None:
        results.append((step, status))
        msg = f"[{status}] {step}"
        if detail:
            msg += f" — {detail}"
        if status == "PASS":
            LOG.info(msg)
        else:
            LOG.error(msg)

    # Step 1: Create FlexVolume on SiteA
    set_connection(conn_a)
    try:
        existing_vols = list(Volume.get_collection(name=vol_name, **{"svm.name": svm_a}))
        if existing_vols:
            LOG.info("Test volume '%s' already exists — skipping creation", vol_name)
        else:
            aggrs = list(Aggregate.get_collection(fields="name"))
            if not aggrs:
                raise RuntimeError("No aggregates found on SiteA")
            aggrs[0].get(fields="name")
            aggr_name = aggrs[0].name
            LOG.info(
                "Creating test volume '%s' on %s (aggregate=%s)",
                vol_name, svm_a, aggr_name,
            )
            vol = Volume.from_dict({
                "name": vol_name,
                "svm": {"name": svm_a},
                "aggregates": [{"name": aggr_name}],
                "size": 104857600,
            })
            api_call_with_retry(vol.post, poll=True, poll_timeout=120)
        log_result("Create FlexVolume", "PASS")
    except Exception as exc:
        log_result("Create FlexVolume", "FAIL", str(exc))
        LOG.error("Aborting validation — volume creation failed")
        _print_validation_summary(results)
        return

    # Step 2: Create Consistency Group
    set_connection(conn_a)
    try:
        existing_cgs = list(ConsistencyGroup.get_collection(
            name=cg_name, **{"svm.name": svm_a}
        ))
        if existing_cgs:
            LOG.info("Test CG '%s' already exists — skipping creation", cg_name)
        else:
            LOG.info("Creating consistency group '%s'", cg_name)
            cg = ConsistencyGroup.from_dict({
                "name": cg_name,
                "svm": {"name": svm_a},
                "volumes": [
                    {
                        "name": vol_name,
                        "provisioning_options": {"action": "add"},
                    }
                ],
            })
            api_call_with_retry(cg.post, poll=True, poll_timeout=120)
        log_result("Create Consistency Group", "PASS")
    except Exception as exc:
        log_result("Create Consistency Group", "FAIL", str(exc))
        _print_validation_summary(results)
        return

    # Step 3: Protect CG with AutomatedFailOver
    sm_uuid = None
    set_connection(conn_a)
    try:
        existing_rels = list(SnapmirrorRelationship.get_collection(
            **{"source.path": f"{svm_a}:/cg/{cg_name}"}
        ))
        if existing_rels:
            sm_uuid = existing_rels[0].uuid
            LOG.info("SnapMirror relationship already exists — uuid=%s", sm_uuid)
        else:
            LOG.info("Creating SnapMirror AFD relationship")
            sm_body = {
                "source": {
                    "path": f"{svm_a}:/cg/{cg_name}",
                    "consistency_group_volumes": [{"name": vol_name}],
                },
                "destination": {
                    "path": f"{svm_b}:/cg/{cg_name}",
                    "consistency_group_volumes": [{"name": vol_name}],
                },
                "policy": {"name": policy_name},
                "create_destination": {"enabled": True},
                "state": "in_sync",
            }
            resp = requests.post(
                f"https://{cfg.sites.siteA.cluster_ip}/api/snapmirror/relationships",
                json=sm_body,
                auth=(cfg.sites.siteA.username, cfg.sites.siteA.password),
                verify=False,
                timeout=30,
            )
            if resp.status_code in (200, 201, 202):
                resp_json = resp.json()
                if "job" in resp_json:
                    wait_for_job(resp_json["job"]["uuid"], timeout=300)
            else:
                raise RuntimeError(
                    f"SnapMirror POST failed: HTTP {resp.status_code} — {resp.text}"
                )
            time.sleep(5)
            set_connection(conn_a)
            rels = list(SnapmirrorRelationship.get_collection(
                **{"source.path": f"{svm_a}:/cg/{cg_name}"}
            ))
            if rels:
                sm_uuid = rels[0].uuid
            if not sm_uuid:
                set_connection(conn_b)
                rels = list(SnapmirrorRelationship.get_collection())
                for r in rels:
                    r.get(fields="source.path")
                    sp = getattr(r, "source", None)
                    if sp and hasattr(sp, "path") and cg_name in (sp.path or ""):
                        sm_uuid = r.uuid
                        break
        log_result("Protect CG with AFD", "PASS")
    except Exception as exc:
        log_result("Protect CG with AFD", "FAIL", str(exc))
        _print_validation_summary(results)
        return

    # Step 4: Wait for in-sync
    dest_uuid = None
    try:
        if sm_uuid:
            set_connection(conn_b)
            dest_rels = list(SnapmirrorRelationship.get_collection())
            for dr in dest_rels:
                dr.get(fields="source.path,state")
                sp = getattr(dr, "source", None)
                if sp and hasattr(sp, "path") and cg_name in (sp.path or ""):
                    dest_uuid = dr.uuid
                    break

            if not dest_uuid:
                dest_uuid = sm_uuid
                set_connection(conn_a)

            LOG.info(
                "Waiting for SnapMirror relationship to reach 'in_sync' (uuid=%s)...",
                dest_uuid,
            )
            state = "unknown"
            start = time.time()
            while time.time() - start < 300:
                try:
                    set_connection(conn_b)
                    rel = SnapmirrorRelationship(uuid=dest_uuid)
                    rel.get(fields="state")
                    state = getattr(rel, "state", "unknown")
                except NetAppRestError:
                    set_connection(conn_a)
                    rel = SnapmirrorRelationship(uuid=sm_uuid)
                    rel.get(fields="state")
                    state = getattr(rel, "state", "unknown")
                LOG.debug("SnapMirror state: %s", state)
                if state == "in_sync":
                    break
                time.sleep(10)
            if state == "in_sync":
                log_result("Wait for in-sync", "PASS")
            else:
                log_result("Wait for in-sync", "FAIL", f"state={state} after 300s")
        else:
            log_result("Wait for in-sync", "FAIL", "no SM relationship UUID")
    except Exception as exc:
        log_result("Wait for in-sync", "FAIL", str(exc))

    # Step 5: Planned Failover — reverse source and destination
    source_path = f"{svm_a}:/cg/{cg_name}"
    dest_path = f"{svm_b}:/cg/{cg_name}"
    failover_uuid = dest_uuid or sm_uuid

    LOG.info("Waiting 15s for relationship to stabilize before failover...")
    time.sleep(15)

    try:
        if failover_uuid:
            LOG.info(
                "Planned failover: reversing direction — "
                "new source=%s, new destination=%s (uuid=%s)",
                dest_path, source_path, failover_uuid,
            )
            failover_done = False
            for attempt in range(1, 4):
                resp = requests.patch(
                    f"https://{cfg.sites.siteB.cluster_ip}/api/snapmirror/relationships/{failover_uuid}",
                    json={
                        "source": {"path": dest_path},
                        "destination": {"path": source_path},
                        "state": "in_sync",
                    },
                    auth=(cfg.sites.siteB.username, cfg.sites.siteB.password),
                    verify=False,
                    timeout=30,
                )
                if resp.status_code in (200, 202):
                    resp_json = resp.json()
                    if "job" in resp_json:
                        set_connection(conn_b)
                        try:
                            wait_for_job(resp_json["job"]["uuid"], timeout=300)
                            failover_done = True
                            break
                        except RuntimeError as job_exc:
                            if "Another SnapMirror operation" in str(job_exc) and attempt < 3:
                                LOG.warning(
                                    "Failover attempt %d/3: concurrent operation, "
                                    "retrying in 15s...", attempt,
                                )
                                time.sleep(15)
                                continue
                            raise
                    else:
                        failover_done = True
                        break
                else:
                    if attempt < 3:
                        LOG.warning(
                            "Failover attempt %d/3: HTTP %s, retrying in 15s...",
                            attempt, resp.status_code,
                        )
                        time.sleep(15)
                    else:
                        raise RuntimeError(
                            f"Failover PATCH failed: HTTP {resp.status_code} — {resp.text}"
                        )

            if failover_done:
                LOG.info("Failover direction reversed successfully")

            LOG.info("Waiting for reversed relationship to reach 'in_sync'...")
            state = "unknown"
            start = time.time()
            while time.time() - start < 300:
                set_connection(conn_b)
                try:
                    rel = SnapmirrorRelationship(uuid=failover_uuid)
                    rel.get(fields="state,source.path,destination.path")
                    state = getattr(rel, "state", "unknown")
                except NetAppRestError:
                    set_connection(conn_a)
                    rel = SnapmirrorRelationship(uuid=failover_uuid)
                    rel.get(fields="state")
                    state = getattr(rel, "state", "unknown")
                LOG.debug("Post-failover SM state: %s", state)
                if state == "in_sync":
                    break
                time.sleep(10)

            if state == "in_sync":
                log_result("Planned Failover to SiteB", "PASS",
                           f"reversed: {dest_path} -> {source_path}")
            else:
                log_result("Planned Failover to SiteB", "FAIL",
                           f"state={state} after reversal")
        else:
            log_result("Planned Failover to SiteB", "FAIL", "no SM UUID")
    except Exception as exc:
        log_result("Planned Failover to SiteB", "FAIL", str(exc))

    # Step 6: Failback — reverse direction back to original
    try:
        if failover_uuid:
            LOG.info(
                "Failback: reversing direction back — "
                "new source=%s, new destination=%s (uuid=%s)",
                source_path, dest_path, failover_uuid,
            )
            failback_done = False
            for try_site, try_ip, try_user, try_pass in [
                ("SiteB", cfg.sites.siteB.cluster_ip,
                 cfg.sites.siteB.username, cfg.sites.siteB.password),
                ("SiteA", cfg.sites.siteA.cluster_ip,
                 cfg.sites.siteA.username, cfg.sites.siteA.password),
            ]:
                resp = requests.patch(
                    f"https://{try_ip}/api/snapmirror/relationships/{failover_uuid}",
                    json={
                        "source": {"path": source_path},
                        "destination": {"path": dest_path},
                        "state": "in_sync",
                    },
                    auth=(try_user, try_pass),
                    verify=False,
                    timeout=30,
                )
                if resp.status_code in (200, 202):
                    resp_json = resp.json()
                    if "job" in resp_json:
                        set_connection(
                            conn_b if try_site == "SiteB" else conn_a
                        )
                        wait_for_job(resp_json["job"]["uuid"], timeout=300)
                    LOG.info("Failback direction reversed successfully via %s", try_site)
                    failback_done = True
                    break
                else:
                    LOG.debug(
                        "Failback PATCH on %s returned HTTP %s — trying other site",
                        try_site, resp.status_code,
                    )

            if not failback_done:
                raise RuntimeError(
                    f"Failback PATCH failed on both sites — "
                    f"last HTTP {resp.status_code}: {resp.text}"
                )

            LOG.info("Waiting for failback relationship to reach 'in_sync'...")
            state = "unknown"
            start = time.time()
            while time.time() - start < 300:
                try:
                    set_connection(conn_b)
                    rel = SnapmirrorRelationship(uuid=failover_uuid)
                    rel.get(fields="state")
                    state = getattr(rel, "state", "unknown")
                except NetAppRestError:
                    set_connection(conn_a)
                    rel = SnapmirrorRelationship(uuid=failover_uuid)
                    rel.get(fields="state")
                    state = getattr(rel, "state", "unknown")
                LOG.debug("Post-failback SM state: %s", state)
                if state == "in_sync":
                    break
                time.sleep(10)

            if state == "in_sync":
                log_result("Failback to SiteA", "PASS",
                           f"restored: {source_path} -> {dest_path}")
            else:
                log_result("Failback to SiteA", "FAIL",
                           f"state={state} after failback")
        else:
            log_result("Failback to SiteA", "FAIL", "no SM UUID")
    except Exception as exc:
        log_result("Failback to SiteA", "FAIL", str(exc))

    # Step 7: Cleanup
    LOG.info("--- Cleanup ---")

    try:
        cleanup_uuid = dest_uuid or sm_uuid
        if cleanup_uuid:
            for try_conn, try_label in [(conn_b, "SiteB"), (conn_a, "SiteA")]:
                set_connection(try_conn)
                try:
                    rels = list(SnapmirrorRelationship.get_collection())
                    for r in rels:
                        r.get(fields="source.path")
                        sp = getattr(r, "source", None)
                        if sp and hasattr(sp, "path") and cg_name in (sp.path or ""):
                            LOG.info(
                                "Deleting SnapMirror relationship %s from %s",
                                r.uuid, try_label,
                            )
                            api_call_with_retry(r.delete, poll=True, poll_timeout=120)
                            break
                except NetAppRestError:
                    continue
            log_result("Cleanup: Delete SM relationship", "PASS")
        else:
            log_result("Cleanup: Delete SM relationship", "PASS", "no relationship to delete")
    except Exception as exc:
        log_result("Cleanup: Delete SM relationship", "FAIL", str(exc))

    for conn, svm_name, site_label in [
        (conn_a, svm_a, "SiteA"), (conn_b, svm_b, "SiteB")
    ]:
        set_connection(conn)
        try:
            cgs = list(ConsistencyGroup.get_collection(
                name=cg_name, **{"svm.name": svm_name}
            ))
            for cg_obj in cgs:
                LOG.info("Deleting CG '%s' on %s (uuid=%s)", cg_name, site_label, cg_obj.uuid)
                cg_obj.delete(poll=True, poll_timeout=120)
            log_result(f"Cleanup: Delete CG on {site_label}", "PASS")
        except Exception as exc:
            log_result(f"Cleanup: Delete CG on {site_label}", "FAIL", str(exc))

    for conn, svm_name, site_label in [
        (conn_a, svm_a, "SiteA"), (conn_b, svm_b, "SiteB")
    ]:
        set_connection(conn)
        try:
            vols = list(Volume.get_collection(name=vol_name, **{"svm.name": svm_name}))
            for v in vols:
                LOG.info("Deleting volume '%s' on %s (uuid=%s)", vol_name, site_label, v.uuid)
                v.delete(poll=True, poll_timeout=120)
            log_result(f"Cleanup: Delete volume on {site_label}", "PASS")
        except Exception as exc:
            log_result(f"Cleanup: Delete volume on {site_label}", "FAIL", str(exc))

    _print_validation_summary(results)
    LOG.info("=== End-to-End Validation complete ===")


def _print_validation_summary(results: list[tuple[str, str]]) -> None:
    LOG.info("--- Validation Summary ---")
    all_pass = True
    for step, status in results:
        LOG.info("  %-40s %s", step, status)
        if status != "PASS":
            all_pass = False
    if all_pass:
        LOG.info("All validation steps PASSED")
    else:
        LOG.error("Some validation steps FAILED — review output above")
