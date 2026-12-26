"""141-route census enforcement (verification slice).

The executing surface is 139 registered playbooks + 2 connected
order routes (hot_scalp, arrival_zone) = 141 live order paths.
The CI scope pin counted those numbers from two separate
declarations (book_evaluation.CONNECTED_GROUPS and the registry);
nothing enforced that the declarations AGREE with each other or
with playbook_registry.CONNECTED_ORDER_ROUTES, that route labels
cannot collide with playbook names, or that every registered
playbook resolves a route label.  This module is that agreement
check as pure data: callers pass the declarations, findings are
named, and the manifest hash binds the exact surface counted.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence

EXPECTED_TOTAL = 141
EXPECTED_CONNECTED = ("hot_scalp", "arrival_zone")


def _dups(values: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value in seen and value not in out:
            out.append(value)
        seen.add(value)
    return out


def build_route_census(
    registry_names: Sequence[str],
    connected_groups: Sequence[tuple[str, str, Sequence[str]]],
    connected_routes: Mapping[str, str],
    route_labels: Mapping[str, str | None],
    *,
    expected_total: int = EXPECTED_TOTAL,
    expected_connected: Sequence[str] = EXPECTED_CONNECTED,
) -> dict:
    """Cross-check every declaration of the order-route surface.

    Returns a manifest dict; ``findings`` empty means the surface
    is exactly ``expected_total`` with all declarations agreeing.
    Nothing is defaulted: a missing label or a disagreeing
    declaration is a named finding, never silently repaired.
    """
    names = list(registry_names)
    group_routes = [route for _key, _label, group in connected_groups
                    for route in group]
    mapping_routes = list(connected_routes)
    findings: list[str] = []

    for dup in _dups(names):
        findings.append(f"duplicate registry name: {dup}")
    for dup in _dups(group_routes):
        findings.append(f"duplicate connected group route: {dup}")
    overlap = sorted(set(names) & set(group_routes))
    for name in overlap:
        findings.append(f"connected route also registered: {name}")
    if set(group_routes) != set(mapping_routes):
        findings.append(
            "connected declarations disagree: groups="
            f"{sorted(group_routes)} routes={sorted(mapping_routes)}")
    if tuple(group_routes) != tuple(expected_connected):
        findings.append(
            f"connected routes {group_routes} != expected "
            f"{list(expected_connected)}")

    labels: dict[str, str] = {}
    for name in names:
        label = route_labels.get(name)
        if not label:
            findings.append(f"no route label resolves for: {name}")
        else:
            labels[name] = label
    connected_labels = dict(connected_routes)
    for route, label in connected_labels.items():
        if not label:
            findings.append(f"connected route has no label: {route}")
        if label in names:
            findings.append(
                f"connected label collides with playbook: {label}")
        if label in labels.values():
            findings.append(
                f"connected label collides with registered "
                f"label: {label}")
    if len(set(connected_labels.values())) != len(connected_labels):
        findings.append("connected route labels are not distinct")

    total = len(names) + len(group_routes)
    if total != expected_total:
        findings.append(
            f"route surface {total} != expected {expected_total} "
            f"({len(names)} registered + {len(group_routes)} "
            "connected)")

    manifest = {
        "registered": len(names),
        "connected": group_routes,
        "connected_labels": connected_labels,
        "total": total,
        "expected_total": expected_total,
        "registry_order_hash": hashlib.sha256(
            "\n".join(names).encode()).hexdigest(),
        "surface_hash": hashlib.sha256(json.dumps(
            {"names": names, "connected": connected_labels,
             "labels": labels}, sort_keys=True).encode()).hexdigest(),
        "findings": findings,
        "ok": not findings,
    }
    return manifest
