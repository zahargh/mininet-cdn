"""Autonomous per-AS latency-aware local preference.

Only the agent ASes change their own inbound LOCAL_PREF. Within a relationship
class latency reorders for min_gain_ms; across classes a lower tier can win only
for cross_tier_gain_ms and never demotes a protected role such as a customer.
"""
import copy
import json
import math

from model import number
from preference import (
    apply_changes, bgp_paths, candidate_routes, initial_plan, is_best,
    path_neighbor, probe_rtt, provider_sites, wait_stable_routes,
)


def realistic_config(model):
    raw = model.config.get("realistic_preference")
    if raw is None:
        raw = {}
    allowed = {"agents", "min_gain_ms", "cross_tier_gain_ms", "protected_roles"}
    if not isinstance(raw, dict) or raw.keys() - allowed:
        raise ValueError("Invalid realistic_preference configuration")
    agents = raw.get("agents", [])
    if (not isinstance(agents, list) or not agents
            or any(not isinstance(name, str) or name not in model.routers for name in agents)
            or len(set(agents)) != len(agents)):
        raise ValueError("realistic_preference.agents must list distinct existing routers")
    min_gain = raw.get("min_gain_ms", 5.0)
    number(min_gain, 0, 10000, "realistic_preference.min_gain_ms")
    cross_tier_gain = raw.get("cross_tier_gain_ms", 15.0)
    number(cross_tier_gain, 0, 10000, "realistic_preference.cross_tier_gain_ms")
    protected = raw.get("protected_roles", ["customer"])
    if (not isinstance(protected, list)
            or any(role not in ("customer", "peer", "provider") for role in protected)
            or len(set(protected)) != len(protected)):
        raise ValueError("realistic_preference.protected_roles must list distinct roles")
    return {
        "agents": list(agents),
        "min_gain_ms": min_gain,
        "cross_tier_gain_ms": cross_tier_gain,
        "protected_roles": list(protected),
    }


def measure_agents(lab, model, agents):
    policy = model.preference_policy
    table = {}
    for router in agents:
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


def selected_neighbor(lab, model, router, prefix):
    paths = bgp_paths(lab, router, prefix)
    best = next((path for path in paths if is_best(path)), None)
    if best is None:
        return None
    neighbor = path_neighbor(model, router, best)
    return None if neighbor is None else neighbor["ip"]


def order_candidates(model, site_rtts, candidates, baseline_neighbor_ip,
                     min_gain_ms, cross_tier_gain_ms=15.0,
                     protected_roles=("customer",)):
    """Order candidates using latency with relationship-tier hysteresis."""
    if not candidates:
        return {}, [], {"baseline": None, "winner": None, "reordered": False,
                        "order": []}, False

    def rtt_of(item):
        return site_rtts.get(item["site"])

    def rank_key(item):
        value = rtt_of(item)
        return (value is None, value if value is not None else 0.0,
                item["neighbor"], item["neighbor_ip"])

    baseline = next((item for item in candidates
                     if item["neighbor_ip"] == baseline_neighbor_ip), None)
    if baseline is None:
        baseline = min(candidates, key=rank_key)
    baseline_rtt = rtt_of(baseline)
    eligible = []
    for candidate in candidates:
        if candidate["neighbor_ip"] == baseline["neighbor_ip"]:
            continue
        candidate_rtt = rtt_of(candidate)
        if candidate_rtt is None:
            continue
        gain = float("inf") if baseline_rtt is None else baseline_rtt - candidate_rtt
        if gain <= 0:
            continue
        same_class = model.preferences[candidate["role"]] == model.preferences[baseline["role"]]
        threshold = min_gain_ms if same_class else max(min_gain_ms, cross_tier_gain_ms)
        if not same_class and baseline["role"] in protected_roles:
            continue
        if gain >= threshold:
            eligible.append((candidate_rtt, gain, candidate))
    winner = baseline
    chosen_gain = 0.0
    cross_tier = False
    if eligible:
        eligible.sort(key=lambda item: (item[0], item[2]["neighbor"], item[2]["neighbor_ip"]))
        _, chosen_gain, winner = eligible[0]
        cross_tier = (model.preferences[winner["role"]]
                      != model.preferences[baseline["role"]])
    remaining = [item for item in candidates
                 if item["neighbor_ip"] != winner["neighbor_ip"]]
    remaining.sort(key=lambda item: (-model.preferences[item["role"]], rank_key(item)))
    final_order = [winner] + remaining
    changed = winner["neighbor_ip"] != baseline["neighbor_ip"]
    top = len(final_order) * 1_000_000
    ordered = [
        dict(item, local_preference=top - index * 1_000_000)
        for index, item in enumerate(final_order)
    ]
    details = {
        "baseline": baseline["neighbor"],
        "baseline_site": baseline["site"],
        "winner": winner["neighbor"],
        "winner_site": winner["site"],
        "gain_ms": round(chosen_gain, 3) if math.isfinite(chosen_gain) else None,
        "reordered": changed,
        "cross_tier": cross_tier,
        "order": [item["neighbor"] for item in final_order],
    }
    assignments = {item["neighbor_ip"]: item["local_preference"] for item in ordered}
    return assignments, ordered, details, changed


def compute_realistic_plan(lab, model, table, settings):
    prefixes = {provider: model.prefix(spec["anycast"])
                for provider, spec in model.config["cdn"]["providers"].items()}
    plan = initial_plan(model)
    details = {}
    paths_cache = {}
    trace_cache = {}
    for router in settings["agents"]:
        details[router] = {}
        for provider, prefix in prefixes.items():
            sites = provider_sites(model, provider)
            site_rtts = {site: table[router][provider][site]["median_ms"] for site in sites}
            candidates = candidate_routes(lab, model, router, prefix, sites,
                                          paths_cache, trace_cache)
            baseline_ip = selected_neighbor(lab, model, router, prefix)
            assignments, ordered, decision, changed = order_candidates(
                model, site_rtts, candidates, baseline_ip,
                settings["min_gain_ms"], settings["cross_tier_gain_ms"],
                settings["protected_roles"])
            plan[router][provider].update(assignments)
            details[router][provider] = {
                "decision": decision,
                "candidates": ordered,
            }
    return plan, details


def apply_realistic_policy(lab):
    model = lab.model
    settings = realistic_config(model)
    print("Measuring RTTs for autonomous local-preference agents: "
          + ", ".join(settings["agents"]), flush=True)
    table = measure_agents(lab, model, settings["agents"])
    prefixes = {provider: model.prefix(spec["anycast"])
                for provider, spec in model.config["cdn"]["providers"].items()}
    current = initial_plan(model)
    rounds = []
    details = None
    for iteration in range(1, 4):
        plan, details = compute_realistic_plan(lab, model, table, settings)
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
            "decisions": copy.deepcopy(details),
        })
    else:
        raise RuntimeError("Autonomous local preference did not stabilize")
    evidence = {
        "settings": settings,
        "policy": model.preference_policy,
        "measurements": table,
        "rounds": rounds,
        "final_plan": copy.deepcopy(current),
        "details": details,
    }
    (lab.directory / "realistic-local-preference.json").write_text(
        json.dumps(evidence, indent=2) + "\n", encoding="ascii")
    return evidence
