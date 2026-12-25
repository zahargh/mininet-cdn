#!/usr/bin/env python3
"""Fetch catalog objects over HTTP from inside a Mininet client namespace."""
import argparse
import ipaddress
import json
import os
import subprocess
import tempfile
import time
from urllib.parse import urlencode
from pathlib import Path

from delivery import DeliveryPolicy, MODES, ObjectMetadata

def command_output(command):
    return subprocess.check_output(command, text=True, stderr=subprocess.STDOUT)

def fetch_object(catalog, provider, metadata, policy, resolver, source, timeout=120, trial=None):
    spec = catalog["providers"][provider]
    method, reason = policy.decision(metadata)
    hostname = policy.hostname(spec["zone"], metadata)
    started = time.perf_counter()
    answer = command_output(["dig", "+short", "+tries=1", "+time=2", "-b", source,
                             "@" + resolver, hostname, "A"]).strip()
    dns_seconds = time.perf_counter() - started
    addresses = []
    for line in answer.splitlines():
        try:
            addresses.append(str(ipaddress.IPv4Address(line)))
        except ipaddress.AddressValueError:
            continue
    if not addresses:
        raise RuntimeError(f"No IPv4 answer for {hostname}: {answer}")
    address = addresses[0]
    if method == "anycast" and address != spec["anycast"]:
        raise RuntimeError(f"Incorrect anycast DNS answer: {address}")
    if method == "dns-based" and address not in spec["sites"].values():
        raise RuntimeError(f"Incorrect DNS replica address: {address}")
    port = catalog["port"]
    path = metadata.path
    if trial is not None:
        path += "?" + urlencode({"trial": trial})
    with tempfile.TemporaryDirectory(prefix="cdn-request-") as temporary:
        headers_path = Path(temporary) / "headers"
        result = command_output([
            "curl", "--noproxy", "*", "--fail", "--silent", "--show-error",
            "--max-time", str(timeout), "--interface", source,
            "--resolve", f"{hostname}:{port}:{address}", "--output", os.devnull,
            "--dump-header", str(headers_path), "--write-out",
            "%{http_code} %{size_download} %{time_total} %{time_connect} %{time_starttransfer}",
            f"http://{hostname}:{port}/{path}",
        ])
        request_seconds = time.perf_counter() - started
        fields = {}
        for line in headers_path.read_text().splitlines():
            key, separator, value = line.partition(":")
            if separator:
                fields[key.lower()] = value.strip()
    status, downloaded, seconds, connect, ttfb = result.split()
    if status != "200" or int(downloaded) != metadata.size_bytes:
        raise RuntimeError(f"{hostname}/{metadata.path}: HTTP {status}, {downloaded} bytes; "
                           f"expected {metadata.size_bytes}")
    if fields.get("x-cdn-provider") != provider or fields.get("x-cdn-site") not in spec["sites"]:
        raise RuntimeError(f"Unexpected provider/site for {hostname}: {fields}")
    if method == "dns-based" and spec["sites"][fields["x-cdn-site"]] != address:
        raise RuntimeError(f"DNS answer/site mismatch for {hostname}: {fields}")
    seconds = float(seconds)
    return dict(provider=provider, object=metadata.path, content_type=metadata.content_type,
                method=method, reason=reason, trial=trial,
                source=source, resolver=resolver, hostname=hostname, address=address,
                size_bytes=int(downloaded), dns_seconds=dns_seconds,
                connect_seconds=float(connect), ttfb_seconds=float(ttfb), seconds=seconds,
                request_seconds=request_seconds,
                goodput_mbps=int(downloaded) * 8 / (seconds * 1e6) if seconds else None,
                site=fields["x-cdn-site"], cache=fields.get("x-cache"))

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--resolver", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--provider", default="alpha")
    parser.add_argument("--object", action="append", dest="objects", help="Repeat to select paths; default: all")
    parser.add_argument("--delivery-mode", choices=MODES)
    parser.add_argument("--dns-threshold-bytes", type=int)
    parser.add_argument("--repeat", type=int, default=2)
    parser.add_argument("--trial", help="Unique query key for an independent cold/warm cache trial")
    parser.add_argument("--request-timeout", type=float, default=120)
    args = parser.parse_args(argv)
    if args.repeat < 1 or args.request_timeout <= 0:
        parser.error("Repeat and request timeout must be positive")
    catalog = json.loads(args.catalog.read_text())
    policy = DeliveryPolicy(args.delivery_mode or catalog["delivery_mode"],
                            args.dns_threshold_bytes if args.dns_threshold_bytes is not None
                            else catalog["dns_threshold_bytes"])
    objects = catalog["providers"][args.provider]["objects"]
    selected = [ObjectMetadata(path=path, **objects[path]) for path in (args.objects or objects)]
    for metadata in selected:
        for repetition in range(args.repeat):
            result = fetch_object(catalog, args.provider, metadata, policy, args.resolver,
                                  args.source, args.request_timeout, args.trial)
            print(json.dumps(dict(result, repetition=repetition + 1)), flush=True)

if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error))
