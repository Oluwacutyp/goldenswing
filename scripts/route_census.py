"""Print the 141-route census manifest; --require-141 exits 3
while any declaration disagrees or the surface is not 141."""
import argparse
import json
import sys

from goldenswing.execution.book_evaluation import CONNECTED_GROUPS
from goldenswing.execution.playbook_registry import (
    CONNECTED_ORDER_ROUTES,
    PLAYBOOK_REGISTRY,
    order_route_for,
)
from goldenswing.execution.route_census import build_route_census


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--require-141", action="store_true")
    args = parser.parse_args()
    names = [spec.name for spec in PLAYBOOK_REGISTRY]
    manifest = build_route_census(
        names, CONNECTED_GROUPS, dict(CONNECTED_ORDER_ROUTES),
        {name: order_route_for(name) for name in names})
    print(json.dumps(manifest, indent=2, sort_keys=True))
    if args.require_141 and not manifest["ok"]:
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
