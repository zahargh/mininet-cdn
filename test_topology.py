"""Collect CDN results on the real, Europe and Pacific topologies."""
import argparse
import os
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

import lab
from experiments import FULL_REQUESTS
from measurement import load_samples, summarize
from reporting import capture_workload, live, read, report_config, table

REGIONS = ("real", "europe", "pacific")


def offline(folder, config):
    """Generate the DNS workload and count objects without starting Mininet."""
    preview = folder / "preview"
    lab.main(["--config", str(config), "--generate", str(preview),
              "--workload", "wikimedia", "--delivery-mode", "dns-based"])
    plan = read(preview / "plan.json")
    counts = Counter(path for _, path in plan["requests"])
    table(folder / "object_counts.csv",
          [dict(object=path, requests=n) for path, n in counts.most_common()])

    model = read(config)
    routers, cdn = model["routers"], model["cdn"]
    alpha = cdn["providers"]["alpha"]
    edges = [name for name, router in routers.items() if router["role"] == "site"]
    return [dict(topology=folder.name, nodes=len(routers), links=len(model["links"]),
                 clients=sum(r["role"] == "client" for r in routers.values()),
                 edges=" ".join(edges), authority=routers[cdn["authority"]]["metro"],
                 resolver=routers[cdn["resolver"]]["metro"], origin=routers[alpha["origin"]]["metro"],
                 default_site=alpha["default_site"], requests=sum(counts.values()), objects=len(counts))]


def rtt(folder, config):
    """Compare the selected site with the fastest measured site for each client."""
    out = folder / "rtt"
    live(out, "demo.py", "--config", config, "--task", "measurements")
    samples = load_samples(out / "measurements.json")
    clients = [name for name, router in read(config)["routers"].items() if router["role"] == "client"]
    expected = Counter((name, method) for name in clients for method in ("dns", "anycast"))
    if Counter((s.vantage, s.mechanism) for s in samples) != expected:
        raise ValueError(f"Incomplete or duplicate RTT records in {out}")
    stats = summarize(samples)
    for row, sample in zip(stats["observations"], samples):
        row["as_path"] = sample.as_path
        if not sample.as_path:
            row["as_path_length"] = None
        if not sample.traceroute:
            row["traceroute_hops"] = None
    table(folder / "clients.csv", stats["observations"])
    return [dict(topology=folder.name, method=method, clients=s["samples"],
                 mean_extra_ms=round(s["mean_absolute_inflation_ms"], 3),
                 mean_ratio=round(s["mean_relative_inflation"], 3),
                 suboptimal_pct=round(100 * s["suboptimal_fraction"], 2))
            for method, s in stats["by_mechanism"].items()]


def median_ms(rows):
    return round(1000 * median(row["request_seconds"] for row in rows), 3)


def cache(folder, config, count):
    """Replay the same requests twice, starting with empty caches each time."""
    routers = read(config)["routers"]
    totals, examples = [], []
    for mode, flags in (("ecs", []), ("no-ecs", ["--no-ecs"])):
        rows = capture_workload(folder / mode, config, "wikimedia", "dns-based",
                                "--limit", count, *flags)
        status = Counter(row["cache"] for row in rows)
        sites = Counter(row["site"] for row in rows)
        hits, misses = status["HIT"], status["MISS"]
        totals.append(dict(topology=folder.name, run=mode, requests=len(rows), hits=hits,
                           misses=misses, other=len(rows) - hits - misses,
                           hit_pct=round(100 * hits / len(rows), 2), median_request_ms=median_ms(rows),
                           site_counts=" ".join(f"{k}={v}" for k, v in sorted(sites.items()))))
        # These positions request the same Wikimedia object from different clients.
        for i in (5, 6, 13):
            row = rows[i - 1]
            examples.append(dict(run=mode, sequence=i, client=row["client"],
                                 city=routers[row["client"]]["metro"], object=row["object"],
                                 address=row["address"], site=row["site"], cache=row["cache"]))
    if read(folder / "ecs/plan.json")["requests"] != read(folder / "no-ecs/plan.json")["requests"]:
        raise ValueError("ECS plans differ")
    table(folder / "examples.csv", examples)
    return totals


def sizes(folder, config):
    """Group transfers by the actual size and delivery method recorded by the client."""
    rows = capture_workload(folder / "sizes", config, "sizes", "mixed")
    groups = defaultdict(list)
    for row in rows:
        groups[row["size_bytes"], row["method"]].append(row)
    return [dict(topology=folder.name, size_bytes=size, method=method, requests=len(group),
                 median_request_ms=median_ms(group), hits=sum(r["cache"] == "HIT" for r in group))
            for (size, method), group in sorted(groups.items())]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=("offline", "rtt", "cache", "sizes"))
    parser.add_argument("--region", choices=REGIONS, help="Limit to one topology")
    parser.add_argument("--quick", action="store_true", help="Cache only, 36 requests per run")
    args = parser.parse_args()
    if args.quick and args.task != "cache":
        parser.error("--quick only applies to cache")

    os.chdir(Path(__file__).resolve().parent)
    tag = "cache-quick" if args.quick else args.task
    root = Path(tempfile.mkdtemp(dir=".", prefix=f"capture-{tag}-")).resolve()
    print("Results directory", root, flush=True)
    print("Assuming healthy edges. PowerDNS health checks are off in the run copies.", flush=True)
    results = []
    for name in [args.region] if args.region else REGIONS:
        folder = root / name
        folder.mkdir()
        config = report_config(folder, name)
        print(f"Running {tag} on {name}", flush=True)
        if args.task == "cache":
            rows = cache(folder, config, 36 if args.quick else FULL_REQUESTS)
        else:
            rows = {"offline": offline, "rtt": rtt, "sizes": sizes}[args.task](folder, config)
        table(folder / "summary.csv", rows)
        results.extend(rows)
        table(root / "comparison.csv", results)


if __name__ == "__main__":
    main()
