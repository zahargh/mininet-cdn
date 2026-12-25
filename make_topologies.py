"""Build the two regional graphs directly from CAIDA and the regional evidence."""
import bz2
import json
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = json.loads((ROOT / "topology/regions.json").read_text())
SCENARIOS = DATA["scenarios"]
CDN_ASN = 13335


@lru_cache(maxsize=1)
def relationships():
    """Only keep CAIDA rows relevant to our selected PeeringDB networks."""
    selected = {CDN_ASN}
    for area in DATA["metros"].values():
        selected.update(area["clients"] + area["transit"])
    rows = []
    with bz2.open(ROOT / "topology" / DATA["caida_file"], "rt") as source:
        for line in source:
            if line.startswith("#") or not line.strip():
                continue
            a, b, rel = map(int, line.split("|")[:3])
            if a in selected and b in selected and rel in (0, -1):
                rows.append((a, b, rel))
    return rows


def network_links(routers):
    """Use CAIDA for relationships and half the Atlas RTT for intercity delay."""
    delays = {frozenset(row["pair"]): row["rtt_ms"] / 2 for row in DATA["atlas"]}
    links = []
    for a, b, rel in relationships():
        # A CDN relationship is attached only at the neighbour's modeled city.
        left, right = f"a{a}", f"a{b}"
        if a == CDN_ASN and right in routers:
            left = routers[right]["metro"]
        if b == CDN_ASN and left in routers:
            right = routers[left]["metro"]
        if left not in routers or right not in routers:
            continue
        x, y = routers[left], routers[right]
        local = x["metro"] == y["metro"]
        # Keep intercity transit and customer links. Assume access peering is local.
        if not local and rel == 0 and "client" in (x["role"], y["role"]):
            continue
        delay = 0.5 if local else delays[frozenset((x["metro"], y["metro"]))]
        links.append(dict(a=left, b=right, delay_ms=delay,
                          relationship="peer" if rel == 0 else "provider-customer"))
    return links


def build(name):
    """Place networks, connect them, then attach the three private lab services."""
    scenario = SCENARIOS[name]
    routers, mappings = {}, {}
    for group, city in enumerate(scenario["metros"], 1):
        area = DATA["metros"][city]
        present = set(map(int, area["exchange_members"])) | set(map(int, area["other_facilities"]))
        required = set(area["clients"] + area["transit"])
        if city in scenario["sites"]:
            required.add(CDN_ASN)
        if required - present:
            raise ValueError(f"Missing PeeringDB evidence for {city}: {required - present}")
        mappings[f"10.254.{group}.0/24"] = area["dns_site"]
        for i, asn in enumerate(area["clients"], 1):
            routers[f"a{asn}"] = dict(asn=asn, role="client", metro=city,
                                     client_ip=f"10.254.{group}.{i}")
        for asn in area["transit"]:
            routers[f"a{asn}"] = dict(asn=asn, role="transit", metro=city)
    for i, city in enumerate(scenario["sites"], 1):
        routers[city] = dict(asn=CDN_ASN, role="site", metro=city, provider="alpha",
                             unicast=f"198.51.100.{10+i}/32")

    links = network_links(routers)
    for service, asn in (("auth", 64512), ("resolver", 64513), ("origin", 64514)):
        parent = "a" + str(scenario["services"][service])
        routers[service] = dict(asn=asn, metro=routers[parent]["metro"],
                                role="resolver" if service == "resolver" else "transit")
        links.append(dict(a=parent, b=service, relationship="provider-customer", delay_ms=1))

    alpha = dict(zone="alpha.test", origin="origin", anycast="203.0.113.1/32",
                 default_site=scenario["default_site"], mappings=mappings,
                 objects={"small.bin": {"size_bytes": 65536},
                          "large.bin": {"size_bytes": 4194304},
                          "forced.bin": {"size_bytes": 32768, "forced_method": "dns-based"}})
    return dict(local_preference=dict(customer=300, peer=200, provider=100),
                timers=dict(keepalive=3, hold=9), link_defaults=dict(bw_mbps=100, loss_pct=0),
                routers=routers, links=links,
                cdn=dict(authority="auth", resolver="resolver", ttl=8, providers={"alpha": alpha}))


if __name__ == "__main__":
    from model import Model
    for name in SCENARIOS:
        model = Model(build(name))
        path = ROOT / f"topology.{name}.json"
        path.write_text(json.dumps(model.config, indent=2) + "\n")
        print(path.name, len(model.routers), "routers,", len(model.links), "links")
