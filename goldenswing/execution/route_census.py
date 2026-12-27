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

The census is pinned, not caller-sized: ``expected_total`` may
only grow the surface past 141 (a deliberate registry expansion
re-pins the hashes in the test), never shrink it below 141, and
``expected_connected`` may not rename the connected routes.
Malformed declarations (non-string, empty, or unhashable names
and labels; a wrong connected-group key or label) are named
findings, never crashes and never silently repaired.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence

EXPECTED_REGISTERED = 139
EXPECTED_TOTAL = 141
EXPECTED_CONNECTED = ("hot_scalp", "arrival_zone")
EXPECTED_CONNECTED_GROUP = ("connected", "connected routes")


def _is_route_name(value: object) -> bool:
    """A route name/label is an exact, non-empty string: no
    coercion, no blank, no surrounding whitespace to hide a
    second spelling of the same route."""
    return (isinstance(value, str) and bool(value)
            and value == value.strip())


def _describe(value: object) -> str:
    """Bounded, crash-free rendering for a finding."""
    try:
        rendered = repr(value)
    except Exception:  # a hostile __repr__ must not crash us
        rendered = "<unrepresentable>"
    if len(rendered) > 80:
        rendered = rendered[:77] + "..."
    return f"{type(value).__name__} {rendered}"


def _dups(values: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value in seen and value not in out:
            out.append(value)
        seen.add(value)
    return out


def _sequence(value: object) -> list | None:
    """List form of a declaration sequence, or None when the
    caller passed a string/bytes/mapping/non-iterable instead
    of a sequence of entries."""
    if isinstance(value, (str, bytes, Mapping)):
        return None
    try:
        return list(value)  # type: ignore[arg-type]
    except TypeError:
        return None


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
    is exactly ``expected_total`` (never below the pinned 141)
    with all declarations agreeing.  Nothing is defaulted: a
    missing label, a disagreeing declaration, or a malformed
    name/label is a named finding, never silently repaired.
    """
    findings: list[str] = []

    # The floor is pinned: an override may describe a grown
    # surface, but shrinking the expectation to fit a smaller
    # surface (or passing a non-integer) is refused by name and
    # the census is judged against 141 regardless.
    if isinstance(expected_total, bool) or not isinstance(
            expected_total, int):
        findings.append(
            "expected_total override refused: "
            f"{_describe(expected_total)} is not an int; "
            f"pinned floor is {EXPECTED_TOTAL}")
        effective_total = EXPECTED_TOTAL
    elif expected_total < EXPECTED_TOTAL:
        findings.append(
            "expected_total override refused: "
            f"{expected_total} shrinks the surface below the "
            f"pinned floor {EXPECTED_TOTAL} "
            f"({EXPECTED_REGISTERED} registered + "
            f"{len(EXPECTED_CONNECTED)} connected)")
        effective_total = EXPECTED_TOTAL
    else:
        effective_total = expected_total

    declared_expected = _sequence(expected_connected)
    if declared_expected is None or tuple(
            declared_expected) != EXPECTED_CONNECTED:
        findings.append(
            "expected_connected override refused: "
            f"{_describe(expected_connected)} != pinned "
            f"{list(EXPECTED_CONNECTED)}")
    pinned_connected = EXPECTED_CONNECTED

    raw_names = _sequence(registry_names)
    names_declared = raw_names is not None
    if raw_names is None:
        findings.append(
            "registry_names is not a sequence of names: "
            f"{_describe(registry_names)}")
        raw_names = []
    names: list[str] = []
    for index, name in enumerate(raw_names):
        if _is_route_name(name):
            names.append(name)
        else:
            findings.append(
                f"registry name at index {index} is not a "
                f"non-empty string: {_describe(name)}")

    raw_groups = _sequence(connected_groups)
    if raw_groups is None:
        findings.append(
            "connected_groups is not a sequence of groups: "
            f"{_describe(connected_groups)}")
        raw_groups = []
    if len(raw_groups) != 1:
        findings.append(
            f"connected groups {len(raw_groups)} != expected "
            "exactly 1 connected group")
    group_routes: list[str] = []
    for index, group in enumerate(raw_groups):
        entry = _sequence(group)
        if entry is None or len(entry) != 3:
            findings.append(
                f"connected group at index {index} is not a "
                f"(key, label, routes) triple: "
                f"{_describe(group)}")
            continue
        key, label, routes = entry
        if key != EXPECTED_CONNECTED_GROUP[0]:
            findings.append(
                f"connected group key mismatch at index "
                f"{index}: {_describe(key)} != expected "
                f"{EXPECTED_CONNECTED_GROUP[0]!r}")
        if label != EXPECTED_CONNECTED_GROUP[1]:
            findings.append(
                f"connected group label mismatch at index "
                f"{index}: {_describe(label)} != expected "
                f"{EXPECTED_CONNECTED_GROUP[1]!r}")
        raw_routes = _sequence(routes)
        if raw_routes is None:
            findings.append(
                f"connected group routes at index {index} is "
                f"not a sequence of names: {_describe(routes)}")
            continue
        for route_index, route in enumerate(raw_routes):
            if _is_route_name(route):
                group_routes.append(route)
            else:
                findings.append(
                    f"connected group route at index {index}"
                    f"[{route_index}] is not a non-empty "
                    f"string: {_describe(route)}")

    if not isinstance(connected_routes, Mapping):
        findings.append(
            "connected_routes is not a mapping: "
            f"{_describe(connected_routes)}")
        connected_routes = {}
    mapping_routes: list[str] = []
    connected_labels: dict[str, str] = {}
    for route, label in connected_routes.items():
        if not _is_route_name(route):
            findings.append(
                "connected route name is not a non-empty "
                f"string: {_describe(route)}")
            continue
        mapping_routes.append(route)
        if label is None or label == "":
            findings.append(
                f"connected route has no label: {route}")
        elif not _is_route_name(label):
            findings.append(
                f"connected route label for {route} is not a "
                f"non-empty string: {_describe(label)}")
        else:
            connected_labels[route] = label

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
    if tuple(group_routes) != pinned_connected:
        findings.append(
            f"connected routes {group_routes} != expected "
            f"{list(pinned_connected)}")

    labels_declared = isinstance(route_labels, Mapping)
    if not labels_declared:
        findings.append(
            "route_labels is not a mapping: "
            f"{_describe(route_labels)}")
        route_labels = {}
    labels: dict[str, str] = {}
    if labels_declared:
        for name in names:
            label = route_labels.get(name)
            if label is None:
                findings.append(
                    f"no route label resolves for: {name}")
            elif not _is_route_name(label):
                findings.append(
                    f"route label for {name} is not a non-empty "
                    f"string: {_describe(label)}")
            else:
                labels[name] = label
    if names_declared and labels_declared:
        name_set = set(names)
        for declared in route_labels:
            if (not _is_route_name(declared)
                    or declared not in name_set):
                findings.append(
                    "route label declared for unregistered name: "
                    f"{_describe(declared)}")

    for route, label in connected_labels.items():
        if label in names:
            findings.append(
                f"connected label collides with playbook: {label}")
        if label in labels.values():
            findings.append(
                f"connected label collides with registered "
                f"label: {label}")
        if label in group_routes or label in mapping_routes:
            findings.append(
                f"connected label collides with connected "
                f"route: {label}")
    if len(set(connected_labels.values())) != len(connected_labels):
        findings.append("connected route labels are not distinct")

    total = len(names) + len(group_routes)
    if total != effective_total:
        findings.append(
            f"route surface {total} != expected {effective_total} "
            f"({len(names)} registered + {len(group_routes)} "
            "connected)")

    manifest = {
        "registered": len(names),
        "connected": group_routes,
        "connected_labels": connected_labels,
        "total": total,
        "expected_total": effective_total,
        "registry_order_hash": hashlib.sha256(
            "\n".join(names).encode()).hexdigest(),
        "surface_hash": hashlib.sha256(json.dumps(
            {"names": names, "connected": connected_labels,
             "labels": labels}, sort_keys=True).encode()).hexdigest(),
        "findings": findings,
        "ok": not findings,
    }
    return manifest
