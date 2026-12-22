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
            "mixed": names[1:], "inconsistent": names}[scenario]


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
