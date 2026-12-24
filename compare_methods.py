"""Compare baseline, oracle latency, realistic local-pref and site-selection methods."""
import argparse
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from measurement import MeasurementSample


METHODS = ("baseline", "oracle-latency", "realistic-local-pref", "site-selection")


def restore_route_maps(lab, model, final_plan):
    from preference import apply_changes, initial_plan, wait_stable_routes
    initial = initial_plan(model)
    changes = {}
    for router in model.routers:
        for provider in model.config["cdn"]["providers"]:
            for neighbor_ip, value in initial[router][provider].items():
                if final_plan[router][provider][neighbor_ip] != value:
                    changes.setdefault(router, []).append((neighbor_ip, provider, value))
    if not changes:
        return
    apply_changes(lab, model, changes)
    prefixes = {provider: model.prefix(spec["anycast"])
                for provider, spec in model.config["cdn"]["providers"].items()}
    wait_stable_routes(lab, model, prefixes)


def wait_services(lab, model, provider):
    from site_selection import serving_sites
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        lab.assert_alive()
        try:
            serving_sites(lab, model, provider)
            return
        except RuntimeError:
            time.sleep(0.3)
    raise RuntimeError("Services did not become ready for comparison")


def measure_matrix(lab, model, provider):
    from preference import probe_rtt, provider_sites
    sites = provider_sites(model, provider)
    policy = model.preference_policy
    matrix = {}
    for client, router in model.routers.items():
        if router.get("role") != "client":
            continue
        address = router.get("client_ip", model.router_ids[client])
        matrix[client] = {
            site: probe_rtt(lab.nodes[client], address, site_address, policy)
            for site, site_address in sites.items()
        }
    return matrix


def analyze(lab, model, provider, matrix):
    from preference import provider_sites
    from stack_checks import Client
    spec = model.config["cdn"]["providers"][provider]
    sites = provider_sites(model, provider)
    name = "any." + spec["zone"]
    address = spec["anycast"].split("/")[0]
    rows = []
    for client_name, client_probes in matrix.items():
        client = Client(lab, client_name)
        serving, cache_status, owner, body = client.fetch(name, address, "object.txt")
        if serving not in sites or owner != provider or body != provider:
            raise RuntimeError(f"Unexpected anycast response for {client_name}")
        candidates = {site: probe["median_ms"] for site, probe in client_probes.items()
                      if probe["alive"]}
        if serving not in candidates:
            raise RuntimeError(f"No RTT sample to serving site {serving}")
        analysis = MeasurementSample(
            client_name, "anycast", name, serving, candidates[serving], candidates
        ).analyze()
        analysis.update(site_probes=client_probes, cache_status=cache_status,
                        anycast_ping_ms=None)
        rows.append(analysis)
    return rows


def print_report(results, output):
    from preference_experiment import summarize_rows
    for method, result in results.items():
        print(f"\n=== {method} ===", flush=True)
        for row in result["rows"]:
            print(
                f"{row['vantage']:9} selected={row['selected_site']:3} "
                f"best={row['best_site']:3} rtt={row['selected_rtt_ms']:6.2f} "
                f"best_rtt={row['best_rtt_ms']:6.2f} "
                f"abs={row['absolute_inflation_ms']:6.2f} "
                f"rel={row['relative_inflation']:5.2f} "
                f"suboptimal={str(row['suboptimal']):5}")
        summary = summarize_rows(result["rows"])
        print("summary:", json.dumps({
            "mean_absolute_inflation_ms": summary["mean_absolute_inflation_ms"],
            "mean_relative_inflation": summary["mean_relative_inflation"],
            "suboptimal_fraction": summary["suboptimal_fraction"],
            "mean_selected_rtt_ms": summary["mean_selected_rtt_ms"],
            "selected_sites": summary["selected_sites"],
        }, indent=2))
        if method == "realistic-local-pref":
            evidence = result["evidence"]
            print("agents:", evidence["settings"]["agents"])
            print("rounds:", len(evidence["rounds"]))
            for round_row in evidence["rounds"]:
                for change in round_row["changes"]:
                    print("realistic change:", json.dumps(change))
                for router, providers in round_row["decisions"].items():
                    for provider, detail in providers.items():
                        if detail["decision"].get("reordered"):
                            print("realistic decision:", router, provider,
                                  json.dumps(detail["decision"]))
        if method == "site-selection":
            evidence = result["evidence"]
            print("selected subset:", evidence["selected"]["sites"])
            for row in evidence["subsets"]:
                print("subset:", row["sites"], "mean_rtt_ms:",
                      None if row["mean_rtt_ms"] is None else round(row["mean_rtt_ms"], 2))
    comparison = {
        "methods": {
            method: {
                "summary": summarize_rows(result["rows"]),
                "rows": result["rows"],
                "evidence": result["evidence"],
            }
            for method, result in results.items()
        }
    }
    if output:
        output.write_text(json.dumps(comparison, indent=2) + "\n", encoding="ascii")
        print("Saved comparison:", output)


def main():
    from lab import main as launch
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path,
                        default=Path(__file__).with_name("topology.compare.json"))
    parser.add_argument("--provider", default="alpha")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    config.setdefault("local_preference_policy", {})["mode"] = "latency"
    with TemporaryDirectory(prefix="compare-") as tmp:
        config_path = Path(tmp) / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")

        def report(lab):
            from preference import apply_latency_policy
            from realistic_preference import apply_realistic_policy
            from site_selection import apply_site_selection
            model = lab.model
            provider = args.provider
            wait_services(lab, model, provider)
            matrix = measure_matrix(lab, model, provider)
            results = {}
            print("\nRunning method: baseline", flush=True)
            results["baseline"] = {"rows": analyze(lab, model, provider, matrix),
                                   "evidence": {}}
            print("\nRunning method: oracle-latency", flush=True)
            evidence = apply_latency_policy(lab)
            results["oracle-latency"] = {"rows": analyze(lab, model, provider, matrix),
                                         "evidence": evidence}
            restore_route_maps(lab, model, evidence["final_plan"])
            print("\nRunning method: realistic-local-pref", flush=True)
            evidence = apply_realistic_policy(lab)
            results["realistic-local-pref"] = {
                "rows": analyze(lab, model, provider, matrix), "evidence": evidence}
            restore_route_maps(lab, model, evidence["final_plan"])
            print("\nRunning method: site-selection", flush=True)
            evidence = apply_site_selection(lab, model, provider)
            results["site-selection"] = {
                "rows": analyze(lab, model, provider, matrix), "evidence": evidence}
            print_report(results, args.output)

        launch(["--config", str(config_path)], demonstration=report, apply_policy=False)


if __name__ == "__main__":
    main()
