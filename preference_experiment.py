"""Compare relationship and latency-aware anycast local preference on a lab."""
import argparse
import json
import statistics
from pathlib import Path
from tempfile import TemporaryDirectory

from measurement import MeasurementSample
from preference import apply_latency_policy, probe_rtt, provider_sites


def anycast_analysis(lab, model, client_name, provider):
    from stack_checks import Client
    client = Client(lab, client_name)
    spec = model.config["cdn"]["providers"][provider]
    sites = provider_sites(model, provider)
    anycast_name = "any." + spec["zone"]
    anycast_ip = spec["anycast"].split("/")[0]
    serving, cache_status, owner, body = client.fetch(anycast_name, anycast_ip, "object.txt")
    if serving not in sites or owner != provider or body != provider:
        raise RuntimeError(f"Unexpected anycast response for {client_name}: "
                           f"{(serving, cache_status, owner, body)}")
    policy = model.preference_policy
    site_probes = {site: probe_rtt(client.node, client.address, address, policy)
                   for site, address in sites.items()}
    candidates = {site: probe["median_ms"] for site, probe in site_probes.items()
                  if probe["alive"]}
    if serving not in candidates:
        raise RuntimeError(f"No RTT sample to serving site {serving}")
    analysis = MeasurementSample(
        client_name, "anycast", anycast_name, serving, candidates[serving], candidates
    ).analyze()
    analysis.update(
        site_probes=site_probes,
        anycast_ping_ms=probe_rtt(client.node, client.address, anycast_ip, policy)["median_ms"],
        cache_status=cache_status,
    )
    return analysis


def summarize_rows(rows):
    anycast_pings = [row["anycast_ping_ms"] for row in rows
                     if row["anycast_ping_ms"] is not None]
    return {
        "samples": len(rows),
        "mean_absolute_inflation_ms": statistics.mean(
            row["absolute_inflation_ms"] for row in rows),
        "mean_relative_inflation": statistics.mean(
            row["relative_inflation"] for row in rows),
        "suboptimal_fraction": statistics.mean(bool(row["suboptimal"]) for row in rows),
        "mean_selected_rtt_ms": statistics.mean(row["selected_rtt_ms"] for row in rows),
        "mean_anycast_ping_ms": statistics.mean(anycast_pings) if anycast_pings else None,
        "selected_sites": {row["vantage"]: row["selected_site"] for row in rows},
    }


def main():
    from lab import main as launch
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path,
                        default=Path(__file__).with_name("topology.preference.json"))
    parser.add_argument("--provider", default="alpha")
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    config.setdefault("local_preference_policy", {})["mode"] = "latency"
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "preference.json"
        path.write_text(json.dumps(config), encoding="utf-8")

        def report(lab):
            model = lab.model
            clients = [name for name, router in model.routers.items()
                       if router.get("role") == "client"]
            before = [anycast_analysis(lab, model, client, args.provider)
                      for client in clients]
            print("Baseline anycast:")
            for row in before:
                print(json.dumps(row))
            application = apply_latency_policy(lab)
            after = [anycast_analysis(lab, model, client, args.provider)
                     for client in clients]
            print("Latency-aware anycast:")
            for row in after:
                print(json.dumps(row))
            summary = {"before": summarize_rows(before), "after": summarize_rows(after)}
            document = {
                "provider": args.provider,
                "policy": model.preference_policy,
                "before": before,
                "after": after,
                "summary": summary,
                "application": application,
            }
            root = lab.stack.root
            (root / "preference.json").write_text(
                json.dumps(document, indent=2) + "\n", encoding="ascii")
            print(json.dumps(summary, indent=2))

        launch(["--config", str(path)], demonstration=report, apply_policy=False)


if __name__ == "__main__":
    main()
