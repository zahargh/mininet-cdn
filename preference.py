"""Measure router-to-site RTTs and apply latency-aware anycast local preferences."""

import copy
import json
import re
import statistics
import subprocess
import time

from node_command import run


LOCAL_PREFERENCE_BASE = 1_000_000


def ping_rtts(node, source, target, samples, interval_s, timeout_s):
    command = ["ping", "-n", "-c", str(samples), "-i", str(interval_s),
               "-W", str(timeout_s), "-I", source, target]
    process = node.popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    limit = max(5, samples * (interval_s + timeout_s) + 5)
    try:
        output, _ = process.communicate(timeout=limit)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        return []
    return [float(value) for value in re.findall(r"time[=<]\s*([\d.]+)\s*ms",
                                                  output.decode(errors="replace"))]


def probe_rtt(node, source, target, policy):
    samples = ping_rtts(node, source, target, policy["samples"],
                        policy["interval_s"], policy["timeout_s"])
    return {"samples": samples,
            "median_ms": statistics.median(samples) if samples else None,
            "alive": bool(samples)}


def provider_sites(model, provider):
    return {name: router["unicast"].split("/")[0]
            for name, router in model.routers.items()
            if router.get("role") == "site" and router.get("provider") == provider}


def rank_groups(site_rtts, tolerance_ms):
    """Group sites into ordered latency bands; unreachable sites are last."""
    alive = sorted((rtt, site) for site, rtt in site_rtts.items() if rtt is not None)
    groups = []
    representative = None
    for rtt, site in alive:
        if groups and rtt - representative <= tolerance_ms:
            groups[-1].append(site)
        else:
            groups.append([site])
            representative = rtt
    dead = sorted(site for site, rtt in site_rtts.items() if rtt is None)
    if dead:
        groups.append(dead)
    return groups


def assign_preferences(model, site_rtts, candidates, tolerance_ms):
    """Return candidates ordered by RTT, with relationship policy as tie-break."""
    groups = rank_groups(site_rtts, tolerance_ms)
    positions = {site: index for index, group in enumerate(groups) for site in group}
    ordered = sorted(candidates, key=lambda item: (
        positions.get(item["site"], len(groups)),
        -model.preferences[item["role"]],
        item["neighbor"],
        item["neighbor_ip"],
    ))
    result = []
    for index, candidate in enumerate(ordered):
        result.append(dict(candidate, local_preference=max(1, LOCAL_PREFERENCE_BASE - index)))
    return result, groups


def path_neighbor(model, router, path):
    peer_id = path.get("peerId")
    if isinstance(path.get("peer"), dict):
        peer_id = peer_id or path["peer"].get("peerId")
    neighbors = model.neighbors[router]
    neighbor = next((item for item in neighbors if item["ip"] == peer_id), None)
    if neighbor is not None:
        return neighbor
    for hop in path.get("nexthops", []):
        hostname = hop.get("hostname")
        neighbor = next((item for item in neighbors if item["name"] == hostname), None)
        if neighbor is not None:
            return neighbor
    return None


def is_best(path):
    value = path.get("bestpath")
    if isinstance(value, dict):
        return bool(value.get("overall"))
    return value is True


def bgp_paths(lab, router, prefix):
    table = json.loads(lab.vty(router, "show bgp ipv4 unicast json"))
    return table.get("routes", {}).get(prefix, [])


def trace_selected_site(lab, model, router, prefix, site_names, paths_cache, trace_cache):
    key = (router, prefix)
    if key in trace_cache:
        return trace_cache[key]
    visited = set()
    current = router
    result = None
    while current not in site_names:
        if current in visited:
            raise RuntimeError(f"Loop tracing {prefix} from {router}")
        visited.add(current)
        path_key = (current, prefix)
        if path_key not in paths_cache:
            paths_cache[path_key] = bgp_paths(lab, current, prefix)
        paths = paths_cache[path_key]
        best = next((path for path in paths if is_best(path)), None)
        if best is None:
            break
        neighbor = path_neighbor(model, current, best)
        if neighbor is None:
            break
        current = neighbor["name"]
    else:
        result = current
    trace_cache[key] = result
    return result


def candidate_routes(lab, model, router, prefix, sites, paths_cache, trace_cache):
    if (router, prefix) not in paths_cache:
        paths_cache[(router, prefix)] = bgp_paths(lab, router, prefix)
    paths = paths_cache[(router, prefix)]
    candidates = {}
    for path in paths:
        neighbor = path_neighbor(model, router, path)
        if neighbor is None:
            continue
        site = trace_selected_site(lab, model, neighbor["name"], prefix, set(sites),
                                   paths_cache, trace_cache)
        if site in sites:
            candidates.setdefault(neighbor["ip"], {
                "neighbor": neighbor["name"],
                "neighbor_ip": neighbor["ip"],
                "role": neighbor["role"],
                "site": site,
            })
    return list(candidates.values())


def measure_latency_table(lab, model, policy):
    table = {}
    for router in model.routers:
        table[router] = {}
        node = lab.nodes[router]
        source = model.router_ids[router]
        for provider in model.config["cdn"]["providers"]:
            sites = provider_sites(model, provider)
            table[router][provider] = {
                site: probe_rtt(node, source, address, policy)
                for site, address in sites.items()
            }
    return table


def compute_plan(lab, model, table):
    providers = model.config["cdn"]["providers"]
    prefixes = {provider: model.prefix(spec["anycast"])
                for provider, spec in providers.items()}
    paths_cache = {}
    trace_cache = {}
    plan = {}
    details = {}
    for router in model.routers:
        plan[router] = {}
        details[router] = {}
        for provider, prefix in prefixes.items():
            sites = provider_sites(model, provider)
            site_rtts = {site: table[router][provider][site]["median_ms"] for site in sites}
            candidates = candidate_routes(lab, model, router, prefix, sites,
                                          paths_cache, trace_cache)
            ordered, groups = assign_preferences(
                model, site_rtts, candidates, model.preference_policy["tolerance_ms"])
            by_ip = {item["neighbor_ip"]: item["local_preference"] for item in ordered}
            plan[router][provider] = {
                neighbor["ip"]: by_ip.get(neighbor["ip"], model.preferences[neighbor["role"]])
                for neighbor in model.neighbors[router]
            }
            details[router][provider] = {"groups": groups, "candidates": ordered}
    return plan, details


def apply_changes(lab, model, changes):
    for router, updates in changes.items():
        if not updates:
            continue
        commands = ["configure terminal"]
        for neighbor_ip, provider, value in updates:
            neighbor = next(item for item in model.neighbors[router] if item["ip"] == neighbor_ip)
            commands.extend([
                f"route-map {model.route_map_in(neighbor)} permit {model.provider_sequence(provider)}",
                f"set local-preference {value}",
                "exit",
            ])
        commands.extend(["end", "clear bgp ipv4 unicast * soft in"])
        args = []
        for command in commands:
            args.extend(["-c", command])
        run(lab.nodes[router], "vtysh", "--vty_socket",
            str(lab.directory / router), *args)


def route_snapshot(lab, model, prefixes):
    snapshot = {}
    for router in model.routers:
        table = json.loads(lab.vty(router, "show bgp ipv4 unicast json"))
        routes = {}
        for provider, prefix in prefixes.items():
            paths = table.get("routes", {}).get(prefix, [])
            best = next((path for path in paths if is_best(path)), None)
            routes[prefix] = None if best is None else [
                best.get("peerId"), best.get("path"), best.get("locPrf")]
        snapshot[router] = routes
    return snapshot


def wait_stable_routes(lab, model, prefixes, timeout=30):
    deadline = time.monotonic() + timeout
    previous = None
    stable_since = None
    while time.monotonic() < deadline:
        lab.assert_alive()
        snapshot = route_snapshot(lab, model, prefixes)
        complete = all(value is not None for routes in snapshot.values()
                       for value in routes.values())
        if complete and snapshot == previous:
            if stable_since is None:
                stable_since = time.monotonic()
            elif time.monotonic() - stable_since >= 1:
                return snapshot
        else:
            previous = snapshot
            stable_since = None
        time.sleep(0.25)
    raise RuntimeError("Anycast routes did not stabilize after preference update")


def initial_plan(model):
    return {
        router: {
            provider: {neighbor["ip"]: model.preferences[neighbor["role"]]
                       for neighbor in model.neighbors[router]}
            for provider in model.config["cdn"]["providers"]
        }
        for router in model.routers
    }


def apply_latency_policy(lab):
    model = lab.model
    if not model.latency_preference:
        raise ValueError("Configure local_preference_policy.mode as latency first")
    policy = model.preference_policy
    prefixes = {provider: model.prefix(spec["anycast"])
                for provider, spec in model.config["cdn"]["providers"].items()}
    print("Measuring router-to-site RTTs for latency-aware local preference", flush=True)
    table = measure_latency_table(lab, model, policy)
    current = initial_plan(model)
    rounds = []
    details = None
    for iteration in range(1, 7):
        plan, details = compute_plan(lab, model, table)
        changes = {}
        for router in model.routers:
            for provider in model.config["cdn"]["providers"]:
                for neighbor_ip, value in plan[router][provider].items():
                    if value != current[router][provider][neighbor_ip]:
                        changes.setdefault(router, []).append((neighbor_ip, provider, value))
        if not changes:
            break
        apply_changes(lab, model, changes)
        for router, updates in changes.items():
            for neighbor_ip, provider, value in updates:
                current[router][provider][neighbor_ip] = value
        wait_stable_routes(lab, model, prefixes)
        rounds.append({
            "iteration": iteration,
            "changes": [
                {"router": router, "neighbor": neighbor_ip, "provider": provider,
                 "local_preference": value}
                for router, updates in changes.items()
                for neighbor_ip, provider, value in updates
            ],
            "plan": copy.deepcopy(current),
        })
    else:
        raise RuntimeError("Latency local preference did not stabilize")
    evidence = {
        "policy": policy,
        "measurements": table,
        "rounds": rounds,
        "final_plan": copy.deepcopy(current),
        "details": details,
    }
    (lab.directory / "local-preference.json").write_text(
        json.dumps(evidence, indent=2) + "\n", encoding="ascii")
    return evidence
