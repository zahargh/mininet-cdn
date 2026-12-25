"""Show one checkpoint or a complete meeting demonstration on the live stack."""
import argparse
import json
import re
import statistics
import time
from dataclasses import asdict
from pathlib import Path

from bgp_dataset import BGPDataset, ObservedRoute
from lab import main as launch
from delivery import DEFAULT_THRESHOLD, MODES
from measurement import MeasurementSample
from node_command import run
from stack_checks import Client, check_stack
from experiments import demo_workload, wait_for_site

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


def get_as_path(lab, node, address):
    data = json.loads(lab.vty(node, f"show bgp ipv4 unicast {address}/32 json"))
    for path in data.get("paths", []):
        if path.get("bestpath", {}).get("overall"):
            return tuple(map(int, path["aspath"]["string"].split()))
    return ()


def service_demo(lab, task):
    samples = []
    for node, router in lab.model.routers.items():
        if router.get("role") != "client":
            continue
        client = Client(lab, node)
        for provider, spec in lab.stack.providers.items():
            dns_name = "cdn." + spec["zone"]
            any_name = "any." + spec["zone"]
            sites = lab.stack.sites(provider)
            # Wait for the daemons and PowerDNS's asynchronous edge health probes.
            wait_for_site(lab, client, dns_name, sites)
            if task == "resolver":
                for delay in (0, 1, lab.stack.ttl + 1):
                    time.sleep(delay)
                    print(run(client.node, "dig", "-b", client.address, "@" + client.resolver,
                              dns_name, "A", "+noall", "+answer").strip(), flush=True)
                continue
            names = {"dns": [dns_name], "anycast": [any_name],
                     "measurements": [dns_name, any_name]}[task]
            candidates = {}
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
                    sample = MeasurementSample(node, mechanism, name, site, candidates[site],
                            candidates, as_path=get_as_path(lab, node, address))
                    samples.append(asdict(sample))
                    print(json.dumps(sample.analyze()))
    if task == "measurements":
        (lab.directory / "measurements.json").write_text(json.dumps(samples, indent=2) + "\n")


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
        elif task == "workload":
            demo_workload(lab)
        else:
            service_demo(lab, task)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("topology.stack.json"))
    parser.add_argument("--timeout", type=float, default=90, help="BGP convergence timeout in seconds")
    parser.add_argument("--task", choices=("all", "workload", *TASKS), default="all")
    parser.add_argument("--no-ecs", action="store_true")
    parser.add_argument("--delivery-mode", choices=MODES, default="mixed")
    parser.add_argument("--dns-threshold-bytes", type=int, default=DEFAULT_THRESHOLD)
    args = parser.parse_args()
    options = ["--config", str(args.config), "--timeout", str(args.timeout),
               "--delivery-mode", args.delivery_mode,
               "--dns-threshold-bytes", str(args.dns_threshold_bytes)]
    if args.no_ecs:
        options.append("--no-ecs")
    launch(options, demonstration=lambda lab: show(lab, args.task))