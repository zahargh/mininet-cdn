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
    start = time.monotonic()
    output = run(client.node, *args)
    elapsed = time.monotonic() - start
    return dict(parse_answer(output), requested_prefix=prefix, resolver=client.resolver,
                lookup_ms=round(elapsed * 1000, 3))
