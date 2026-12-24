"""Small repeatable request plans for the existing Mininet CDN client."""
import gzip
import json
from collections import Counter
from itertools import cycle
from pathlib import Path
from uuid import uuid4

from node_command import run
from stack_checks import Client, eventually

DEFAULT_TRACE = Path(__file__).resolve().parent / "data" / "cache-t-00-day-600.tsv"
FULL_REQUESTS = 600
KIB = 1024
MIB = 1024 * KIB
FILE_SIZES = (KIB, 64 * KIB, MIB, 4 * MIB, 64 * MIB, 128 * MIB)


def wikimedia_sample(trace, limit):
    """Read requests in file order from a Wikimedia text or upload TSV, optionally gzipped."""
    paths, objects = [], {}
    total = 0
    reader = gzip.open if trace.suffix == ".gz" else open
    with reader(trace, "rt", encoding="utf-8") as source:
        for i, line in enumerate(source, 1):
            fields = line.rstrip("\r\n").split("\t")
            if not line.strip() or fields[0] == "relative_unix":
                continue
            if len(fields) not in (4, 5):
                raise ValueError(f"Expected Wikimedia TSV at line {i}")
            # A stable URL per hashed ID allows repeat requests to hit the cache.
            path = f"wiki-{int(fields[1])}.bin"
            size = int(fields[-2])
            if size < 0:
                raise ValueError(f"Negative size at line {i}")
            if path not in objects:
                total += size
                if total > 256 * MIB:
                    raise ValueError("Sample catalog exceeds 256 MiB. Reduce --limit.")
                objects[path] = {"size_bytes": size}
            paths.append(path)
            if len(paths) == limit:
                break
    if len(paths) != limit:
        raise ValueError(f"Only {len(paths)} requests in trace. Reduce --limit.")
    return objects, paths


def make_plan(model, profile, *, limit=None, trace=DEFAULT_TRACE):
    """Build the origin catalog, then assign requests to clients in turn."""
    clients = [n for n, r in model.routers.items() if r.get("role") == "client"]
    provider = model.config["cdn"]["providers"].get("alpha")
    if not clients or provider is None:
        raise ValueError("These experiments need clients and provider alpha")

    if limit is not None and limit < 1:
        raise ValueError("Request count must be positive")
    if profile == "wikimedia":
        objects, paths = wikimedia_sample(trace, limit or FULL_REQUESTS)
    elif profile == "sizes":
        objects = {f"size-{size}.bin": {"size_bytes": size} for size in FILE_SIZES}
        # Each client gets one turn at this size before the next size starts.
        paths = [path for path in objects for _ in clients]
    else:
        raise ValueError(f"Unknown workload {profile}")

    requests = list(zip(cycle(clients), paths))
    if limit is not None and limit > len(requests):
        raise ValueError(f"Use a limit between 1 and {len(requests)}")
    provider["objects"] = objects
    # Leave explicit provider and site limits intact, including small-cache trials.
    if provider.get("cache") is None:
        provider["cache"] = {}
    if isinstance(provider["cache"], dict):
        provider["cache"].setdefault("size_mb", 256)
    return requests[:limit]


def prepare_plan(model, args):
    """Record the exact settings used for either a preview or a live run."""
    profile = "wikimedia" if args.wikimedia else args.workload
    trace = args.wikimedia or DEFAULT_TRACE
    requests = make_plan(model, profile, limit=args.limit, trace=trace)
    plan = dict(profile=profile, config=args.config.name, ecs=not args.no_ecs,
                delivery_mode=args.delivery_mode, dns_threshold_bytes=args.dns_threshold_bytes,
                requests=requests)
    if profile == "wikimedia":
        plan["trace"] = trace.name
    return plan


def wait_for_site(lab, client, hostname, sites):
    """Report where to look if the DNS daemons fail during startup."""
    try:
        eventually(lambda: client.lookup(hostname) in sites.values(), True)
    except RuntimeError as error:
        auth = lab.directory / lab.stack.authority / "service.log"
        resolver = lab.directory / lab.stack.resolver / "service.log"
        raise RuntimeError(f"DNS failed for {hostname} from {client.address}. "
                           f"See {auth} and {resolver}") from error


def fetch(client, stack, provider, *options, timeout):
    script = Path(__file__).with_name("workload.py").resolve()
    output = run(client.node, "python3", str(script), "--catalog", str(stack.catalog_path),
                 "--resolver", client.resolver, "--source", client.address,
                 "--provider", provider, *options, timeout=timeout)
    return [json.loads(line) for line in output.splitlines()]


def save_results(lab, results):
    lab.assert_alive()
    (lab.directory / "workload.json").write_text(json.dumps(results, indent=2) + "\n")
    for field in ("method", "site", "cache"):
        print(field, dict(Counter(r[field] for r in results)))


def run_plan(lab, requests):
    """Replay the request order, sharing each URL across clients and replicas."""
    zone = lab.stack.providers["alpha"]["zone"]
    sites = lab.stack.sites("alpha")
    clients = {node: Client(lab, node) for node in sorted({node for node, _ in requests})}
    for client in clients.values():
        wait_for_site(lab, client, "cdn." + zone, sites)

    results = []
    for index, (node, path) in enumerate(requests, 1):
        record, = fetch(clients[node], lab.stack, "alpha", "--object", path, "--repeat", "1",
                        "--request-timeout", "300", timeout=315)
        results.append(dict(record, client=node, sequence=index))
        print(f"{index}/{len(requests)} {node} {path} {record['method']} "
              f"{record['site']} {record['cache']}", flush=True)
    save_results(lab, results)


def demo_workload(lab):
    """Keep the optional five-fetch demo separate from the trace replay."""
    results = []
    trial = uuid4().hex
    for node, router in lab.model.routers.items():
        if router.get("role") != "client":
            continue
        client = Client(lab, node)
        for provider, spec in lab.stack.providers.items():
            wait_for_site(lab, client, "cdn." + spec["zone"], lab.stack.sites(provider))
            records = fetch(client, lab.stack, provider, "--repeat", "5", "--trial", trial,
                            timeout=len(lab.stack.objects[provider]) * 250 + 15)
            for record in records:
                results.append(dict(record, client=node))
                print(json.dumps(results[-1]), flush=True)
    save_results(lab, results)
