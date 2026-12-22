"""Capture the resolver-authority exchange in the authority namespace."""
import json
import signal
import subprocess
import time

from node_command import run
from stack_checks import Client, eventually


def exchange(path):
    import dns.message
    from scapy.all import IP, UDP, TCP, PcapReader
    with PcapReader(str(path)) as packets:
        for packet in packets:
            if IP not in packet:
                continue
            if TCP in packet:
                raise RuntimeError("TCP DNS observed. Inspect the pcap for stream reassembly.")
            if UDP not in packet:
                continue
            msg = dns.message.from_wire(bytes(packet[UDP].payload)[:packet[UDP].len - 8])
            if not msg.question or msg.question[0].rdtype != 1:
                continue
            ecs = next((o for o in msg.options if o.otype == 8), None)
            yield dict(time=float(packet.time), hostname=str(msg.question[0].name).lower().rstrip("."),
                       response=bool(msg.flags & 0x8000), id=msg.id,
                       prefix=f"{ecs.address}/{ecs.srclen}" if ecs else None,
                       scope=ecs.scopelen if ecs else None)


def annotate(row, events):
    matched = [e for e in events if row["started"] <= e["time"] <= row["ended"]
               and e["hostname"] == row["hostname"].lower()]
    queries = [e for e in matched if not e["response"]]
    replies = [e for e in matched if e["response"]]
    return dict(row, authority_queries=len(queries), wire_prefixes=[e["prefix"] for e in queries],
                wire_scopes=[e["scope"] for e in replies])


def check_capture(results, log):
    import re
    if re.search(r"(?m)^[1-9]\d* packets dropped by kernel", log):
        raise RuntimeError("Kernel dropped packets during DNS capture")
    for row in results:
        if row["phase"] in ("before", "after_expiry"):
            if not row["authority_queries"] or not row["wire_scopes"]:
                raise RuntimeError(f"Missing upstream query or reply at {row['phase']}")
        if row["phase"] == "after_expiry" and row["stale"]:
            raise RuntimeError("Resolver still stale after expiry")
    if not any(r["authority_queries"] for r in results):
        raise RuntimeError("No upstream A queries captured")


def observe(lab, rows):
    import dns.message
    import scapy.all
    stack = lab.stack
    node = lab.nodes[stack.authority]
    resolver = lab.model.router_ids[stack.resolver]
    authority = lab.model.router_ids[stack.authority]
    path = stack.root / "authority.pcap"
    samples = []
    with path.open("wb") as out, (stack.root / "capture.log").open("wb") as err:
        proc = node.popen(["tcpdump", "--immediate-mode", "-nn", "-i", "any", "-U", "-s", "0", "-w", "-",
                           f"host {resolver} and host {authority} and port 53"],
                          stdout=out, stderr=err)
        try:
            eventually(lambda: (stack.root / "capture.log").stat().st_size > 0 or proc.poll() is not None, True, 6)
            time.sleep(0.5)
            if proc.poll() is not None:
                raise RuntimeError("Capture failed. See capture.log")
            with (stack.root / "raw.jsonl").open("w") as raw:
                for row in rows:
                    samples.append(row)
                    print(json.dumps(row), file=raw, flush=True)
            # Allow the last response to reach the pcap before stopping tcpdump.
            time.sleep(2)
        finally:
            proc.send_signal(signal.SIGINT)
            proc.wait(timeout=10)
    if proc.returncode:
        raise RuntimeError("Capture failed. See capture.log")
    events = list(exchange(path))
    results = []
    with (stack.root / "ecs.jsonl").open("w") as output:
        for row in samples:
            result = annotate(row, events)
            results.append(result)
            print(json.dumps(result), file=output)
            print(result, flush=True)
    check_capture(results, (stack.root / "capture.log").read_text())


def change_rows(lab):
    from ecs_experiment import lookup, subnet
    stack = lab.stack
    name = next(n for n, r in lab.model.routers.items() if r.get("role") == "client")
    client = Client(lab, name)
    prefix = subnet(client.address, stack.ecs_bits, True) if stack.ecs else None
    directory = stack.root / stack.authority
    authority = lab.model.router_ids[stack.authority]
    for provider, spec in stack.providers.items():
        sites = stack.sites(provider)
        old = sites[spec["default_site"]]
        new = next(ip for ip in sites.values() if ip != old)
        zone = spec["zone"]
        hostname = "trial." + zone

        def direct():
            return run(client.node, "dig", "+short", "+tries=1", "+time=2", "-b",
                       client.address, "@" + authority, hostname, "A").strip()

        def read(phase, expected):
            answer = lookup(client, hostname, prefix)
            return dict(answer, phase=phase, provider=provider, client=name, authoritative=expected,
                        stale=answer["address"] != expected, configured_ttl=stack.ttl)

        eventually(direct, old)
        first = {}
        def ready():
            first.update(read("before", old))
            return not first["stale"]
        eventually(ready, True)
        yield first
        path = directory / (zone + ".zone")
        original = path.read_text()
        updated = original.replace("trial IN A " + old, "trial IN A " + new).replace(
            "hostmaster (1 ", "hostmaster (2 ")
        stage = path.with_suffix(".tmp")
        stage.write_text(updated)
        stage.replace(path)
        run(lab.nodes[stack.authority], "pdns_control", "--socket-dir=" + str(directory),
            "bind-reload-now", zone)
        eventually(direct, new)
        yield read("after_change", new)
        deadline = first["ended"] + first["remaining_ttl"]
        time.sleep(max(0, deadline - time.time() - 2))
        yield read("near_expiry", new)
        time.sleep(max(0, deadline - time.time() + 2))
        last = read("after_expiry", new)
        yield last
