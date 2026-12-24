"""Provider-side anycast site selection using RTT measurements and announcements."""
import itertools
import json
import math
import statistics
import time

from node_command import run
from preference import probe_rtt, provider_sites


def client_names(model):
    return [name for name, router in model.routers.items()
            if router.get("role") == "client"]


def candidate_subsets(sites):
    ordered = sorted(sites)
    for size in range(1, len(ordered) + 1):
        for subset in itertools.combinations(ordered, size):
            yield list(subset)


def score_subsets(outcomes, rtts):
    rows = []
    for subset, served in outcomes.items():
        costs = []
        for client, site in served.items():
            value = rtts[client].get(site)
            costs.append(value)
        valid = bool(costs) and all(value is not None and math.isfinite(value)
                                    for value in costs)
        rows.append({
            "sites": list(subset),
            "served": dict(served),
            "mean_rtt_ms": statistics.mean(costs) if valid else None,
        })
    return rows


def choose_best_subset(outcomes, rtts):
    rows = score_subsets(outcomes, rtts)
    valid = [row for row in rows if row["mean_rtt_ms"] is not None]
    if not valid:
        raise RuntimeError("No announced subset reached every client")
    return min(valid, key=lambda row: (
        row["mean_rtt_ms"], -len(row["sites"]), row["sites"]))


def selection_algorithm(model):
    raw = model.config.get("site_selection", {})
    if not isinstance(raw, dict) or raw.keys() - {"algorithm"}:
        raise ValueError("Invalid site_selection configuration")
    algorithm = raw.get("algorithm", "exhaustive")
    if algorithm not in ("exhaustive", "greedy"):
        raise ValueError("site_selection.algorithm must be exhaustive or greedy")
    return algorithm


def set_site_announcement(lab, model, site, prefix, enabled):
    asn = model.routers[site]["asn"]
    verb = "network" if enabled else "no network"
    commands = ["configure terminal", f"router bgp {asn}",
                "address-family ipv4 unicast", f"{verb} {prefix}", "end"]
    args = []
    for command in commands:
        args.extend(["-c", command])
    run(lab.nodes[site], "vtysh", "--vty_socket", str(lab.directory / site), *args)


def serving_sites(lab, model, provider):
    from stack_checks import Client
    spec = model.config["cdn"]["providers"][provider]
    name = "any." + spec["zone"]
    address = spec["anycast"].split("/")[0]
    sites = provider_sites(model, provider)
    observed = {}
    for client_name in client_names(model):
        serving, _, owner, body = Client(lab, client_name).fetch(name, address, "object.txt")
        if serving not in sites or owner != provider or body != provider:
            raise RuntimeError(f"Unexpected anycast response for {client_name}")
        observed[client_name] = serving
    return observed


def wait_enabled_subset(lab, model, provider, enabled, timeout=30):
    deadline = time.monotonic() + timeout
    previous = None
    while time.monotonic() < deadline:
        lab.assert_alive()
        try:
            observed = serving_sites(lab, model, provider)
        except RuntimeError:
            observed = None
        valid = observed is not None and all(site in enabled for site in observed.values())
        if valid and observed == previous:
            return observed
        previous = observed if valid else None
        time.sleep(0.4)
    raise RuntimeError(f"Clients did not settle on subset {sorted(enabled)}")


def measure_provider_rtts(lab, model, provider):
    policy = model.preference_policy
    sites = provider_sites(model, provider)
    matrix = {}
    for client_name in client_names(model):
        addressed = model.routers[client_name]
        target = addressed.get("client_ip", model.router_ids[client_name])
        matrix[client_name] = {}
        for site, source in sites.items():
            matrix[client_name][site] = probe_rtt(lab.nodes[site], source, target, policy)
    return matrix


def activate_subset(lab, model, provider, prefix, sites, active, desired, outcomes):
    key = tuple(sorted(desired))
    changed = False
    for site in sites:
        want = site in desired
        have = site in active
        if want != have:
            set_site_announcement(lab, model, site, prefix, want)
            if want:
                active.add(site)
            else:
                active.remove(site)
            changed = True
    if changed or key not in outcomes:
        outcomes[key] = wait_enabled_subset(lab, model, provider, desired)
    return outcomes[key]


def greedy_select(lab, model, provider, prefix, sites, rtts, outcomes):
    active = set(sites)
    current = set(sites)
    activate_subset(lab, model, provider, prefix, sites, active, current, outcomes)

    def score(enabled):
        key = tuple(sorted(enabled))
        row = score_subsets({key: outcomes[key]}, rtts)[0]
        return row["mean_rtt_ms"]

    while len(current) > 1:
        current_score = score(current)
        best_site = None
        best_score = current_score
        for site in sorted(current):
            candidate = current - {site}
            activate_subset(lab, model, provider, prefix, sites, active,
                            candidate, outcomes)
            candidate_score = score(candidate)
            if (candidate_score is not None
                    and (best_score is None or candidate_score < best_score - 1e-9)):
                best_site = site
                best_score = candidate_score
        if best_site is None:
            if active != current:
                activate_subset(lab, model, provider, prefix, sites, active,
                                current, outcomes)
            break
        current.remove(best_site)
        activate_subset(lab, model, provider, prefix, sites, active, current, outcomes)
    key = tuple(sorted(current))
    if key not in outcomes:
        activate_subset(lab, model, provider, prefix, sites, active, current, outcomes)
    elif active != current:
        activate_subset(lab, model, provider, prefix, sites, active, current, outcomes)
    return current


def apply_site_selection(lab, model, provider):
    spec = model.config["cdn"]["providers"][provider]
    prefix = model.prefix(spec["anycast"])
    sites = sorted(provider_sites(model, provider))
    algorithm = selection_algorithm(model)
    print("Measuring provider site-to-client RTTs and selecting sites "
          f"({algorithm})", flush=True)
    matrix = measure_provider_rtts(lab, model, provider)
    rtts = {client: {site: probe["median_ms"] for site, probe in probes.items()}
            for client, probes in matrix.items()}
    outcomes = {}
    if algorithm == "exhaustive":
        active = set(sites)
        for subset in candidate_subsets(sites):
            activate_subset(lab, model, provider, prefix, sites, active,
                            set(subset), outcomes)
        rows = score_subsets(outcomes, rtts)
        selected = choose_best_subset(outcomes, rtts)
        chosen = set(selected["sites"])
        activate_subset(lab, model, provider, prefix, sites, active, chosen, outcomes)
    else:
        chosen = greedy_select(lab, model, provider, prefix, sites, rtts, outcomes)
        rows = score_subsets(outcomes, rtts)
        selected = next(row for row in rows if set(row["sites"]) == chosen)
    evidence = {
        "provider": provider,
        "algorithm": algorithm,
        "sites": sites,
        "measurements": matrix,
        "subsets": rows,
        "selected": selected,
    }
    (lab.directory / "site-selection.json").write_text(
        json.dumps(evidence, indent=2) + "\n", encoding="ascii")
    return evidence
