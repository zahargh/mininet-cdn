"""Controlled HTTP cache experiments on a fresh Mininet lab."""
import os
import time
from pathlib import Path
from tempfile import NamedTemporaryFile


OBJECT = "cache-version.txt"


def publish(stack, provider, version):
    """Replace only the experiment object, preserving the workload files."""
    if type(version) is not int or version < 1:
        raise ValueError("Expected positive version")
    origin = stack.providers[provider]["origin"]
    target = stack.root / origin / "objects" / OBJECT
    # Static Nginx validators use whole seconds and length.
    if target.exists():
        while int(time.time()) <= int(target.stat().st_mtime):
            time.sleep(0.05)
    with NamedTemporaryFile(dir=target.parent, delete=False) as out:
        out.write(f"{provider}:v{version}\n".encode())
    staged = Path(out.name)
    try:
        staged.chmod(0o644)
        os.replace(staged, target)
    finally:
        staged.unlink(missing_ok=True)
    return time.monotonic()


def purge(stack, provider, selected=None):
    """Invalidate the trial URL between requests on a quiescent lab."""
    import hashlib
    sites = stack.sites(provider)
    targets = set(sites if selected is None else selected)
    if targets - sites.keys():
        raise ValueError("Site outside provider")
    origin = stack.providers[provider]["origin"]
    key = f"{stack.model.router_ids[origin]}:8081/{OBJECT}"
    # Nginx flat cache filename for the explicit proxy_cache_key.
    filename = hashlib.md5(key.encode(), usedforsecurity=False).hexdigest()
    removed = []
    for site in sorted(targets):
        entry = stack.root / site / "cache" / filename
        if entry.is_file():
            entry.unlink()
            removed.append(site)
    return removed


def warm_sites(sites, scenario):
    names = sorted(sites)
    return {"cold": [], "hot": names, "partial": names[:1],
            "mixed": names[1:], "inconsistent": names, "revalidate": names}[scenario]


def sample(client, stack, provider, site, version, phase, changed=None):
    spec = stack.providers[provider]
    start = time.monotonic()
    actual, status, owner, body = client.fetch(
        "cdn." + spec["zone"], stack.sites(provider)[site], OBJECT)
    end = time.monotonic()
    if (actual, owner) != (site, provider) or body not in (provider + ":v1", provider + ":v2"):
        raise RuntimeError(f"Unexpected response from {site}: {body}")
    return dict(provider=provider, site=site, phase=phase, status=status,
                current=version, served=int(body[-1]), stale=body != f"{provider}:v{version}",
                timestamp=time.time(), latency_ms=(end-start)*1000,
                elapsed=None if changed is None else end-changed)


def trial(lab, provider, scenario, invalidate, interval, timeout):
    from stack_checks import Client, eventually
    stack = lab.stack
    sites = stack.sites(provider)
    node = next(n for n, r in lab.model.routers.items() if r.get("role") == "client")
    client = Client(lab, node)
    publish(stack, provider, 1)
    for site in sites:
        # Probe a different URL until Nginx and the origin are ready.
        eventually(lambda: client.fetch("cdn." + stack.providers[provider]["zone"],
                                       sites[site], OBJECT + "?ready=1")[0], site)
    for site in warm_sites(sites, scenario):
        yield sample(client, stack, provider, site, 1, "warm")
    for site in sites:
        yield sample(client, stack, provider, site, 1, "baseline")
    if scenario == "revalidate":
        from cdn_stack import cache_policy
        ttl = max(cache_policy(stack.providers[provider].get("cache"),
                               stack.model.routers[site].get("cache"))["ttl"] for site in sites)
        time.sleep(ttl + 2)
        for phase in ("revalidate", "reuse"):
            for site in sites:
                yield sample(client, stack, provider, site, 1, phase)
        return
    changed = publish(stack, provider, 2)
    if scenario == "inconsistent":
        invalidate = [sorted(sites)[0]]
    if invalidate is not None:
        targets = set(sites) if invalidate == ["all"] else set(invalidate)
        removed = purge(stack, provider, targets)
        print("Invalidated files at", removed, flush=True)
    pending = set(sites)
    while pending:
        for site in sorted(pending):
            row = sample(client, stack, provider, site, 2, "update", changed)
            yield row
            if not row["stale"]:
                pending.remove(site)
        remaining = timeout - (time.monotonic() - changed)
        if remaining <= 0 or not pending:
            break
        time.sleep(min(interval, remaining))


def summarize(rows):
    from statistics import mean
    result = {}
    for phase in ("baseline", "update", "revalidate", "reuse"):
        samples = [r for r in rows if r["phase"] == phase]
        if not samples:
            continue
        result[phase] = dict(count=len(samples), mean_ms=mean(r["latency_ms"] for r in samples),
                             stale_ratio=mean(r["stale"] for r in samples))
        for status in ("HIT", "MISS", "EXPIRED", "REVALIDATED", "DISABLED"):
            result[phase][status] = mean(r["status"] == status for r in samples)
    if "revalidate" in result:
        return result
    fresh = {r["site"]: None for r in rows}
    for r in rows:
        if r["phase"] == "update" and not r["stale"] and fresh[r["site"]] is None:
            fresh[r["site"]] = r["elapsed"]
    result["first_fresh_s"] = fresh
    result["consistency_s"] = None if None in fresh.values() else max(fresh.values(), default=None)
    return result


def verify_revalidation(rows, sites, origin_304):
    expected = {"warm": "MISS", "baseline": "HIT", "revalidate": "REVALIDATED", "reuse": "HIT"}
    for site in sites:
        observed = [(r["phase"], r["status"]) for r in rows if r["site"] == site]
        if observed != list(expected.items()):
            raise RuntimeError(f"Unexpected revalidation sequence on {site}: {observed}")
    if origin_304 != len(sites) or any(r["served"] != 1 for r in rows):
        raise RuntimeError("Expected unchanged v1 and one origin 304 per edge")


def main():
    import argparse
    import json
    import math
    from lab import main as launch
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("topology.stack.json"))
    parser.add_argument("--provider", default="alpha")
    parser.add_argument("--scenario", choices=["cold", "hot", "partial", "mixed", "inconsistent", "revalidate"],
                        default="hot")
    parser.add_argument("--purge", nargs="+", help="Site names or all")
    parser.add_argument("--interval", type=float, default=1)
    parser.add_argument("--timeout", type=float, default=75)
    args = parser.parse_args()
    if not all(math.isfinite(x) and x > 0 for x in (args.interval, args.timeout)):
        parser.error("Use positive finite times")
    if args.scenario in ("inconsistent", "revalidate") and args.purge:
        parser.error("This scenario controls its own cache state")

    def report(lab):
        root = lab.stack.root
        spec = lab.stack.providers[args.provider]
        rows = []
        with (root / "cache.jsonl").open("w") as out:
            for row in trial(lab, args.provider, args.scenario, args.purge, args.interval, args.timeout):
                rows.append(row)
                print(json.dumps(row), file=out, flush=True)
        summary = summarize(rows)
        log = root / spec["origin"] / "access.log"
        summary["origin_requests"] = sum(f"GET /{OBJECT} HTTP/" in line
                                         for line in log.read_text().splitlines())
        summary["origin_304"] = sum(f'GET /{OBJECT} HTTP/' in line and '" 304 ' in line
                                    for line in log.read_text().splitlines())
        summary["settings"] = vars(args)
        output = json.dumps(summary, indent=2, default=str)
        (root / "cache-summary.json").write_text(output)
        print(output)
        if args.scenario == "revalidate":
            verify_revalidation(rows, lab.stack.sites(args.provider), summary["origin_304"])
        elif summary["consistency_s"] is None:
            raise RuntimeError("Timed out before all sites served v2")

    launch(["--config", str(args.config)], demonstration=report)


if __name__ == "__main__":
    main()
