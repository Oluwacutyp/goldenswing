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



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # Named codes only; argv values are never echoed.
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _tokens(argv):
    # Exact argv snapshot (hostile26): argv=123 crashed
    # list(), str char-split dispatched, dict/generator
    # keys/items dispatched as tokens.
    if argv is not None and type(argv) not in (list, tuple):
        return None
    tokens = list(sys.argv[1:] if argv is None else argv)
    if any(type(t) is not str for t in tokens):
        return None
    seen = set()
    for tok in tokens:
        if tok.startswith("--"):
            name = tok[2:].split("=", 1)[0]
            if name in seen:
                return None
            seen.add(name)
    return tokens

def main(argv=None) -> int:
    tokens = _tokens(argv)
    if tokens is None:
        print("usage: bad_input", file=sys.stderr)
        return 2
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--require-141", action="store_true")
    if tokens in (["-h"], ["--help"]):
        parser.print_help()
        return 0
    if any(t in ("-h", "--help") for t in tokens):
        print("usage: bad_input", file=sys.stderr)
        return 2
    args = parser.parse_args(tokens)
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
