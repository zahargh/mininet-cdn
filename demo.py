"""Show one checkpoint or a complete meeting demonstration on the live stack."""
import argparse
import json
import re
import statistics
import time

from bgp_dataset import BGPDataset, ObservedRoute
from lab import main as launch
from measurement import MeasurementSample
from node_command import run
from stack_checks import Client, check_stack, eventually

TASKS = ("environment", "topology", "bgp", "dataset", "anycast", "dns", "resolver",
         "measurements", "integrated")


def replay(lab, node, prefix):
    """Replay the paths FRR currently exposes at this router for one prefix."""
    table = json.loads(lab.vty(node, "show bgp ipv4 unicast json"))
    neighbors = {n["ip"]: n for n in lab.model.neighbors[node]}
    records = []
    for path in table["routes"].get(prefix, []):
        hop = next((h["ip"] for h in path.get("nexthops", []) if h.get("ip") in neighbors), None)
        if hop is None:
            continue
        neighbor = neighbors[hop]
        records.append(dict(vantage=node, prefix=prefix, as_path=path["path"], next_hop=hop,
                            relationship=neighbor["role"], neighbor_asn=lab.model.routers[neighbor["name"]]["asn"],
                            local_pref=path.get("locPrf", lab.model.preferences[neighbor["role"]])))
    if records:
        print(json.dumps({"input_paths": records, "replay": BGPDataset(
            ObservedRoute.from_dict(r) for r in records).report()}, indent=2))


def median_rtt(client, address):
    output = run(client.node, "ping", "-n", "-I", client.address, "-c", "5", "-W", "1", address)
    samples = [float(t) for t in re.findall(r"time=([\d.]+) ms", output)]
    if len(samples) != 5:
        raise RuntimeError(f"Incomplete RTT sample from {client.address} to {address}: {output}")
    return statistics.median(samples)


def service_demo(lab, task):
    for node, router in lab.model.routers.items():
        if router.get("role") != "client":
            continue
        client = Client(lab, node)
        for provider, spec in lab.stack.providers.items():
            dns_name = "cdn." + spec["zone"]
            any_name = "any." + spec["zone"]
            sites = lab.stack.sites(provider)
            # Wait for the daemons and PowerDNS's asynchronous edge health probes.
            eventually(lambda: client.lookup(dns_name) in sites.values(), True)
            if task == "resolver":
                for delay in (0, 1, lab.stack.ttl + 1):
                    time.sleep(delay)
                    print(run(client.node, "dig", "-b", client.address, "@" + client.resolver,
                              dns_name, "A", "+noall", "+answer").strip(), flush=True)
                continue
            names = {"dns": [dns_name], "anycast": [any_name],
                     "measurements": [dns_name, any_name]}[task]
            if task == "measurements":
                candidates = {site: median_rtt(client, addr) for site, addr in sites.items()}
            for name in names:
                address = client.lookup(name)
                site, cache, served_provider, body = client.fetch(name, address, "object.txt")
                if served_provider != provider or body != provider or site not in sites:
                    raise RuntimeError(f"Unexpected response for {name} from {site}")
                print(node, name, address, site, cache)
                if task == "measurements":
                    mechanism = "dns" if name == dns_name else "anycast"
                    sample = MeasurementSample(node, mechanism, name, site, candidates[site], candidates)
                    print(json.dumps(sample.analyze()))


def show(lab, selected):
    for task in TASKS if selected == "all" else (selected,):
        print(f"\n=== {task} ===", flush=True)
        if task == "environment":
            print("Running nodes:", ", ".join(lab.nodes))
            print("Application processes:", [(node, cmd[0]) for node, cmd in lab.stack.services])
        elif task == "topology":
            print(json.dumps(lab.model.links, indent=2))
        elif task in ("bgp", "dataset"):
            for node, router in lab.model.routers.items():
                if router.get("role", "transit") != "transit":
                    continue
                for provider in lab.stack.providers.values():
                    prefix = provider["anycast"]
                    if task == "bgp":
                        print(node, lab.vty(node, "show bgp ipv4 unicast " + prefix))
                    else:
                        replay(lab, node, prefix)
        elif task == "integrated":
            check_stack(lab)
        else:
            service_demo(lab, task)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", choices=("all", *TASKS), default="all")
    parser.add_argument("--no-ecs", action="store_true")
    args = parser.parse_args()
    launch(["--no-ecs"] if args.no_ecs else [], demonstration=lambda lab: show(lab, args.task))
