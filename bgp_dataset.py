"""Replayable BGP route-selection model for RIS/RouteViews/BGPStream exports."""

import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path

from model import Model


@dataclass(frozen=True)
class ObservedRoute:
    vantage: str
    prefix: str
    site: str | None
    neighbor_asn: int
    local_pref: int
    as_path: tuple[int, ...]
    next_hop: str | None = None
    timestamp: str | None = None

    @classmethod
    def from_dict(cls, value, preferences=None):
        path_value = value.get("as_path", value.get("as-path", []))
        if isinstance(path_value, str):
            path = tuple(int(token) for token in re.findall(r"\d+", path_value))
        else:
            path = tuple(int(asn) for asn in path_value)
        local_pref = value.get("local_pref", value.get("local-preference"))
        if local_pref is None:
            relation = value.get("relationship", "provider")
            local_pref = (preferences or {"customer": 300, "peer": 200, "provider": 100})[relation]
        return cls(
            vantage=str(value["vantage"]), prefix=str(value["prefix"]),
            site=value.get("site"), neighbor_asn=int(value.get("neighbor_asn", value.get("neighbor-as", 0))),
            local_pref=int(local_pref), as_path=path, next_hop=value.get("next_hop"),
            timestamp=value.get("timestamp"),
        )

    def as_dict(self):
        return {
            "vantage": self.vantage, "prefix": self.prefix, "site": self.site,
            "neighbor_asn": self.neighbor_asn, "local_pref": self.local_pref,
            "as_path": list(self.as_path), "next_hop": self.next_hop,
            "timestamp": self.timestamp,
        }


class BGPDataset:
    def __init__(self, routes):
        self.routes = list(routes)

    @classmethod
    def load(cls, path, preferences=None):
        text = Path(path).read_text(encoding="utf-8").strip()
        try:
            values = json.loads(text)
        except json.JSONDecodeError:
            values = [json.loads(line) for line in text.splitlines() if line.strip()]
        if isinstance(values, dict):
            values = values.get("routes", [])
        return cls(ObservedRoute.from_dict(value, preferences) for value in values)

    def best_routes(self):
        grouped = {}
        for route in self.routes:
            grouped.setdefault((route.vantage, route.prefix), []).append(route)
        selected = {}
        for key, candidates in grouped.items():
            selected[key] = min(candidates, key=lambda route: (
                -route.local_pref, len(route.as_path), route.as_path,
                route.next_hop or "", route.site or "",
            ))
        return selected

    def report(self):
        return [route.as_dict() for route in self.best_routes().values()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--config", type=Path, help="Topology JSON supplying local-preference values")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    preferences = Model.load(args.config).preferences if args.config else None
    result = {"routes": BGPDataset.load(args.dataset, preferences).report()}
    output = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(output, encoding="ascii")
    else:
        print(output, end="")


if __name__ == "__main__":
    main()
