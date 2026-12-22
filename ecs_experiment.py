"""Opt-in ECS experiment for the running Mininet stack."""
import argparse
import ipaddress
import json
import re
import time

from lab import main as launch
from node_command import run
from stack_checks import Client, eventually


def subnet(address, bits, enabled):
    if not 1 <= bits <= 32:
        raise ValueError("Choose an IPv4 prefix length from 1 to 32")
    return str(ipaddress.IPv4Network(f"{address}/{bits}", strict=False)) if enabled else "0.0.0.0/0"


def parse_answer(output):
    answer = re.search(r"^\S+\s+(\d+)\s+IN\s+A\s+([\d.]+)", output, re.M)
    if not answer:
        raise RuntimeError(f"No IPv4 answer: {output}")
    ecs = re.search(r"CLIENT-SUBNET:\s*([\d.]+/\d+)/(\d+)", output)
    return dict(address=answer[2], remaining_ttl=int(answer[1]),
                response_prefix=ecs[1] if ecs else None, scope=int(ecs[2]) if ecs else None)


def lookup(client, hostname, prefix):
    args = ["dig", "+tries=1", "+time=2", "+nocookie", "-b", client.address,
            "@" + client.resolver, hostname, "A"]
    if prefix is not None:
        args.append("+subnet=" + prefix)
    started = time.time()
    start = time.monotonic()
    output = run(client.node, *args)
    elapsed = time.monotonic() - start
    return dict(parse_answer(output), hostname=hostname, started=started, ended=time.time(), requested_prefix=prefix, resolver=client.resolver,
                lookup_ms=round(elapsed * 1000, 3))


def dns_rows(lab, bits, selected, wait_ttl):
    stack = lab.stack
    clients = {n: Client(lab, n) for n, r in lab.model.routers.items() if r.get("role") == "client"}
    if not clients or selected - clients.keys():
        raise ValueError(f"Available clients: {sorted(clients)}")
    for provider, spec in stack.providers.items():
        hostname = "cdn." + spec["zone"]
        sites = {ip: site for site, ip in stack.sites(provider).items()}
        for phase in ["first", "repeat"] + (["expired"] if wait_ttl else []):
            if phase == "expired":
                time.sleep(stack.ttl + 1)
            for name, client in clients.items():
                prefix = subnet(client.address, bits, not selected or name in selected) if stack.ecs else None
                def probe():
                    answer = lookup(client, hostname, prefix)
                    if answer["address"] not in sites:
                        raise RuntimeError("Unknown DNS destination")
                    result.update(answer)
                    return True
                result = {}
                eventually(probe, True)
                yield dict(result, timestamp=time.time(), kind="dns", phase=phase, client=name,
                           provider=provider, site=sites[result["address"]], configured_ttl=stack.ttl)


def edge_rows(lab):
    from uuid import uuid4
    name = next(n for n, r in lab.model.routers.items() if r.get("role") == "client")
    client = Client(lab, name)
    for provider, spec in lab.stack.providers.items():
        path = "object.txt?trial=" + uuid4().hex
        for site, address in lab.stack.sites(provider).items():
            for expected in ("MISS", "HIT"):
                actual, status, owner, body = client.fetch("cdn." + spec["zone"], address, path)
                if (actual, owner) != (site, provider):
                    raise RuntimeError("Unexpected edge or provider")
                yield dict(kind="http", timestamp=time.time(), client=name, site=site,
                           provider=provider, path=path, expected=expected, observed=status)
                if status != expected:
                    raise RuntimeError(f"{site}: expected {expected}, got {status}")


def main():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("topology.stack.json"))
    parser.add_argument("--bits", type=int, default=24)
    parser.add_argument("--clients", nargs="+", help="Only these clients disclose a subnet")
    parser.add_argument("--no-ecs", action="store_true")
    parser.add_argument("--wait-ttl", action="store_true")
    parser.add_argument("--ttl", type=int, choices=[20, 60, 300])
    parser.add_argument("--observe", action="store_true")
    parser.add_argument("--change", action="store_true")
    parser.add_argument("--edges", action="store_true")
    args = parser.parse_args()
    if args.clients and args.no_ecs:
        parser.error("--clients requires ECS")
    subnet("127.0.0.1", args.bits, True)

    def report(lab):
        from dns_observe import observe, change_rows
        if args.observe or args.change:
            rows = (change_rows(lab) if args.change else
                    dns_rows(lab, args.bits, set(args.clients or []), args.wait_ttl))
            observe(lab, rows)
            if args.edges:
                for row in edge_rows(lab):
                    print(row)
            return
        with (lab.stack.root / "ecs.jsonl").open("w") as out:
            from itertools import chain
            dns = dns_rows(lab, args.bits, set(args.clients or []), args.wait_ttl)
            for row in chain(dns, edge_rows(lab) if args.edges else ()):
                print(json.dumps(row), file=out, flush=True)
                print(row, flush=True)

    config = json.loads(args.config.read_text())
    config["cdn"]["ecs_bits"] = args.bits
    if args.ttl:
        config["cdn"]["ttl"] = args.ttl
    if args.change:
        if args.clients or args.wait_ttl:
            parser.error("--change uses one client and waits for TTL automatically")
        config["cdn"]["trial_record"] = True
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "experiment.json"
        path.write_text(json.dumps(config))
        launch(["--config", str(path)] + (["--no-ecs"] if args.no_ecs else []), demonstration=report)


if __name__ == "__main__":
    main()
