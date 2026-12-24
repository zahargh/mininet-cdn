"""Dependency-free topology validation, addressing, and FRR configuration."""

import ipaddress
import json
import math
import re
from pathlib import Path


def number(value, low, high, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a number")
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{label} must be between {low} and {high}")


def preference_policy(config):
    options = dict(mode="relationship", samples=5, interval_s=0.2,
                   timeout_s=1, tolerance_ms=0.5)
    if config is None:
        return options
    if not isinstance(config, dict) or config.keys() - options.keys():
        raise ValueError("Invalid local_preference_policy")
    options.update(config)
    if options["mode"] not in ("relationship", "latency"):
        raise ValueError("local_preference_policy.mode must be relationship or latency")
    if type(options["samples"]) is not int or not 1 <= options["samples"] <= 50:
        raise ValueError("local_preference_policy.samples must be an integer from 1 to 50")
    for key, low, high in (("interval_s", 0.001, 10), ("timeout_s", 0.1, 60),
                           ("tolerance_ms", 0, 10000)):
        number(options[key], low, high, f"local_preference_policy.{key}")
    return options


def provider_tag(name):
    return name.upper().replace("-", "_")


class Model:
    def __init__(self, config):
        self.config = config
        self.routers = config["routers"]
        if not 1 <= len(self.routers) <= 250:
            raise ValueError("Use between 1 and 250 routers")
        self.preferences = config["local_preference"]
        for role in ("customer", "peer", "provider"):
            number(self.preferences[role], 1, 4294967295, "local preference")
            if not isinstance(self.preferences[role], int):
                raise ValueError("Local preference must be an integer")
        if not self.preferences["customer"] > self.preferences["peer"] > self.preferences["provider"]:
            raise ValueError("Require customer > peer > provider local preference")
        self.preference_policy = preference_policy(config.get("local_preference_policy"))
        timers = config["timers"]
        for key in ("keepalive", "hold"):
            number(timers[key], 1, 65535, key)
            if not isinstance(timers[key], int):
                raise ValueError("BGP timers must be integers")
        if timers["hold"] < max(3, 3 * timers["keepalive"]):
            raise ValueError("Hold time must be at least three keepalive intervals")
        self.origins = {}
        self.router_ids = {}
        providers = config["cdn"]["providers"]
        provider_prefixes = {name: self.prefix(spec["anycast"]) for name, spec in providers.items()}
        if len(set(provider_prefixes.values())) != len(providers):
            raise ValueError("Providers must have distinct anycast prefixes")
        service_addresses = set(provider_prefixes.values())
        for index, (name, router) in enumerate(self.routers.items(), 1):
            if not re.fullmatch(r"[a-z][a-z0-9]{0,7}", name):
                raise ValueError("Router names must be 1-8 lowercase letters/digits, starting with a letter")
            asn = router["asn"]
            if isinstance(asn, bool) or not isinstance(asn, int) or not 1 <= asn <= 4294967294:
                raise ValueError(f"Invalid ASN for {name}")
            role = router.get("role", "transit")
            if role not in ("transit", "client", "resolver", "site"):
                raise ValueError(f"Invalid role for {name}")
            address = f"10.255.0.{index}"
            self.router_ids[name] = address
            self.origins[name] = [address + "/32"]
            if "client_ip" in router:
                client = self.prefix(router["client_ip"] + "/32")
                if role != "client" or client in service_addresses:
                    raise ValueError("Invalid or duplicate client address")
                service_addresses.add(client)
                self.origins[name].append(client)
            if role == "site":
                unicast = self.prefix(router["unicast"])
                if unicast in service_addresses:
                    raise ValueError("Site unicast addresses must be unique and not anycast")
                service_addresses.add(unicast)
                anycast = provider_prefixes[router["provider"]]
                self.origins[name].extend([unicast, anycast])
        if not any(router.get("role") == "site" for router in self.routers.values()):
            raise ValueError("At least one CDN site is required")
        self.links = []
        self.neighbors = {name: [] for name in self.routers}
        seen = set()
        if len(config["links"]) > 16384:
            raise ValueError("Too many links for the 10.0.0.0/16 allocation")
        for index, original in enumerate(config["links"]):
            link = dict(config["link_defaults"], **original)
            left, right = link["a"], link["b"]
            pair = frozenset((left, right))
            if left not in self.routers or right not in self.routers or left == right or pair in seen:
                raise ValueError(f"Invalid or duplicate link: {left}, {right}")
            seen.add(pair)
            if link["relationship"] not in ("peer", "provider-customer"):
                raise ValueError("Relationship must be peer or provider-customer (a provides b)")
            if self.routers[left]["asn"] == self.routers[right]["asn"]:
                raise ValueError("This base models eBGP links only; same-AS sites stay disconnected")
            for key, low, high in (("delay_ms", 0, 10000), ("bw_mbps", 0.001, 1000), ("loss_pct", 0, 100)):
                number(link[key], low, high, key)
            base = int(ipaddress.IPv4Address("10.0.0.0")) + index * 4
            link["a_ip"] = str(ipaddress.IPv4Address(base + 1))
            link["b_ip"] = str(ipaddress.IPv4Address(base + 2))
            for local, remote, local_ip, remote_ip, role in (
                (left, right, link["a_ip"], link["b_ip"], "peer" if link["relationship"] == "peer" else "customer"),
                (right, left, link["b_ip"], link["a_ip"], "peer" if link["relationship"] == "peer" else "provider"),
            ):
                self.neighbors[local].append({"name": remote, "ip": remote_ip, "local_ip": local_ip, "role": role})
            self.links.append(link)
        reachable = {next(iter(self.routers))}
        while True:
            expanded = reachable | {neighbor["name"] for name in reachable for neighbor in self.neighbors[name]}
            if expanded == reachable:
                break
            reachable = expanded
        if reachable != set(self.routers):
            raise ValueError("Topology must be connected")
    @staticmethod
    def prefix(value):
        prefix = ipaddress.IPv4Network(value, strict=True)
        if prefix.prefixlen != 32:
            raise ValueError("Service addresses must be IPv4 /32 prefixes")
        if any(prefix.overlaps(ipaddress.IPv4Network(pool)) for pool in ("10.0.0.0/16", "10.255.0.0/24", "127.0.0.0/8")):
            raise ValueError("Service address overlaps reserved lab addressing")
        return str(prefix)

    @classmethod
    def load(cls, path):
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    @property
    def latency_preference(self):
        return self.preference_policy["mode"] == "latency"

    @staticmethod
    def anycast_prefix_list(provider):
        return "ANYCAST_" + provider_tag(provider)

    def route_map_in(self, neighbor):
        if self.latency_preference:
            return f"IN_{neighbor['role'].upper()}_{neighbor['name'].upper()}"
        return f"IN-{neighbor['role'].upper()}"

    def provider_sequence(self, provider):
        return (list(self.config["cdn"]["providers"]).index(provider) + 1) * 10

    def bgp_config(self, name, anycast_overrides=None):
        anycast_overrides = anycast_overrides or {}
        lines = [f"hostname {name}", "log stdout informational", "!"]
        for index, prefix in enumerate(self.origins[name], 1):
            lines.append(f"ip prefix-list OWN seq {index * 10} permit {prefix}")
        if self.latency_preference:
            for provider, spec in self.config["cdn"]["providers"].items():
                lines.append(f"ip prefix-list {self.anycast_prefix_list(provider)} "
                             f"seq 10 permit {self.prefix(spec['anycast'])}")
        lines.extend(["bgp community-list standard FROM-CUSTOMER permit 65000:1", "!"])
        for role, tag in (("customer", 1), ("peer", 2), ("provider", 3)):
            lines.extend([
                f"route-map IN-{role.upper()} permit 10",
                f" set local-preference {self.preferences[role]}",
                f" set community 65000:{tag}", "!",
            ])
        if self.latency_preference:
            tags = {"customer": 1, "peer": 2, "provider": 3}
            for neighbor in self.neighbors[name]:
                role = neighbor["role"]
                route_map = self.route_map_in(neighbor)
                for provider in self.config["cdn"]["providers"]:
                    value = anycast_overrides.get((neighbor["ip"], provider), self.preferences[role])
                    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 4294967295:
                        raise ValueError("Anycast local preference must be an integer")
                    lines.extend([
                        f"route-map {route_map} permit {self.provider_sequence(provider)}",
                        f" match ip address prefix-list {self.anycast_prefix_list(provider)}",
                        f" set local-preference {value}",
                        f" set community 65000:{tags[role]}", "!",
                    ])
                lines.extend([
                    f"route-map {route_map} permit 10000",
                    f" set local-preference {self.preferences[role]}",
                    f" set community 65000:{tags[role]}", "!",
                ])
        lines.extend([
            "route-map OUT-CUSTOMER permit 10", "!",
            "route-map OUT-UPSTREAM permit 10", " match ip address prefix-list OWN", "!",
            "route-map OUT-UPSTREAM permit 20", " match community FROM-CUSTOMER", "!",
            "route-map OUT-UPSTREAM deny 100", "!",
            f"router bgp {self.routers[name]['asn']}",
            f" bgp router-id {self.router_ids[name]}",
            " bgp ebgp-requires-policy", " no bgp default ipv4-unicast",
            " bgp network import-check",
            f" timers bgp {self.config['timers']['keepalive']} {self.config['timers']['hold']}",
        ])
        for neighbor in self.neighbors[name]:
            lines.append(f" neighbor {neighbor['ip']} remote-as {self.routers[neighbor['name']]['asn']}")
        lines.append(" address-family ipv4 unicast")
        for prefix in self.origins[name]:
            lines.append(f"  network {prefix}")
        for neighbor in self.neighbors[name]:
            address, role = neighbor["ip"], neighbor["role"]
            outbound = "OUT-CUSTOMER" if role == "customer" else "OUT-UPSTREAM"
            lines.extend([
                f"  neighbor {address} activate",
                f"  neighbor {address} route-map {self.route_map_in(neighbor)} in",
                f"  neighbor {address} route-map {outbound} out",
            ])
        lines.extend([" exit-address-family", "!", ""])
        return "\n".join(lines)

    def write_configs(self, directory, overrides=None):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        for name in self.routers:
            router_dir = directory / name
            router_dir.mkdir(exist_ok=True)
            (router_dir / "zebra.conf").write_text(f"hostname {name}\nlog stdout informational\n", encoding="ascii")
            (router_dir / "bgpd.conf").write_text(
                self.bgp_config(name, (overrides or {}).get(name)), encoding="ascii")
        (directory / "addressing.json").write_text(json.dumps({
            "router_ids": self.router_ids, "origins": self.origins, "links": self.links,
        }, indent=2) + "\n", encoding="ascii")
