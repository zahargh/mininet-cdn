#!/usr/bin/env python3
"""Probe DNS and anycast delivery at a fixed cadence from inside one client namespace.

One long-lived process per client avoids the startup cost of dig and curl, which
would otherwise dominate short convergence intervals. Every probe runs in its own
thread, so a probe that times out never delays the next round. Timestamps use
CLOCK_MONOTONIC, which all Mininet namespaces on one host share.
"""
import argparse
import json
import signal
import socket
import struct
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor


def encode_query(hostname, query_id, subnet=None):
    """Build an A query, optionally with an EDNS Client Subnet /24 option."""
    labels = b"".join(bytes([len(part)]) + part.encode("ascii")
                      for part in hostname.rstrip(".").split("."))
    message = (struct.pack("!6H", query_id, 0x0100, 1, 0, 0, 0 if subnet is None else 1)
               + labels + b"\0" + struct.pack("!2H", 1, 1))
    if subnet is not None:
        option = struct.pack("!3H2B", 8, 7, 1, 24, 0) + socket.inet_aton(subnet)[:3]
        message += b"\0" + struct.pack("!2HIH", 41, 1232, 0, len(option)) + option
    return message


def skip_name(message, offset):
    while True:
        length = message[offset]
        if length & 0xC0 == 0xC0:
            return offset + 2
        offset += 1
        if length == 0:
            return offset
        offset += length


def parse_answer(message):
    """Return the first A record and its remaining TTL."""
    _, flags, questions, answers, _, _ = struct.unpack("!6H", message[:12])
    if flags & 0xF:
        raise ValueError(f"rcode-{flags & 0xF}")
    offset = 12
    for _ in range(questions):
        offset = skip_name(message, offset) + 4
    for _ in range(answers):
        offset = skip_name(message, offset)
        kind, _, ttl, length = struct.unpack("!2HIH", message[offset:offset + 10])
        offset += 10
        if kind == 1 and length == 4:
            return socket.inet_ntoa(message[offset:offset + 4]), ttl
        offset += length
    raise ValueError("no-address")


def resolve(source, resolver, hostname, query_id, timeout, subnet=None):
    deadline = time.monotonic() + timeout
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as channel:
        channel.bind((source, 0))
        channel.connect((resolver, 53))
        channel.send(encode_query(hostname, query_id, subnet))
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise socket.timeout()
            channel.settimeout(remaining)
            message = channel.recv(4096)
            if len(message) >= 12 and message[:2] == struct.pack("!H", query_id):
                return parse_answer(message)


def parse_response(raw):
    head, separator, body = raw.partition(b"\r\n\r\n")
    if not separator:
        raise ValueError("truncated")
    lines = head.decode("latin-1").split("\r\n")
    fields = {}
    for line in lines[1:]:
        key, _, value = line.partition(":")
        fields[key.lower()] = value.strip()
    return int(lines[0].split()[1]), fields, body


def fetch(source, address, port, hostname, path, timeout):
    """Return connect time, total time and the parsed response."""
    started = time.monotonic()
    deadline = started + timeout
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as channel:
        channel.bind((source, 0))
        channel.settimeout(timeout)
        channel.connect((address, port))
        connected = time.monotonic()
        channel.sendall((f"GET /{path} HTTP/1.1\r\nHost: {hostname}:{port}\r\n"
                         "Connection: close\r\n\r\n").encode("ascii"))
        chunks = []
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise socket.timeout()
            channel.settimeout(remaining)
            chunk = channel.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
    return connected - started, time.monotonic() - started, parse_response(b"".join(chunks))


def reason(error):
    if isinstance(error, socket.timeout):
        return "timeout"
    if isinstance(error, ConnectionRefusedError):
        return "refused"
    if isinstance(error, ConnectionResetError):
        return "reset"
    if isinstance(error, OSError) and error.errno:
        return f"errno-{error.errno}"
    return str(error) or type(error).__name__


def probe(options, mechanism, sequence):
    """Send one request. A failure is a measurement, so it is recorded and not raised."""
    hostname = options.dns_name if mechanism == "dns" else options.anycast_name
    row = dict(client=options.client, mechanism=mechanism, round=sequence, started=time.monotonic(),
               address=None if mechanism == "dns" else options.anycast_address,
               ttl=None, dns_ms=None, rtt_ms=None, total_ms=None, site=None, cache=None,
               ok=False, stage="dns" if mechanism == "dns" else "http", error=None)
    try:
        if mechanism == "dns":
            begun = time.monotonic()
            row["address"], row["ttl"] = resolve(options.source, options.resolver, hostname,
                                                 sequence & 0xFFFF, options.timeout)
            row["dns_ms"] = round((time.monotonic() - begun) * 1000, 3)
            row["stage"] = "http"
        connect, total, (status, fields, body) = fetch(
            options.source, row["address"], options.port, hostname, options.path, options.timeout)
        row.update(rtt_ms=round(connect * 1000, 3), total_ms=round(total * 1000, 3),
                   site=fields.get("x-cdn-site"), cache=fields.get("x-cache"))
        if status != 200:
            raise ValueError(f"http-{status}")
        if body.decode("latin-1").strip() != options.expect:
            raise ValueError("wrong-object")
        row["ok"] = True
    except (OSError, ValueError, IndexError, struct.error) as error:
        row["error"] = reason(error)
    row["ended"] = time.monotonic()
    return row


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("client", "source", "resolver", "dns-name", "anycast-name", "anycast-address", "expect"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--path", default="object.txt")
    parser.add_argument("--interval", type=float, default=0.25)
    parser.add_argument("--timeout", type=float, default=1.0)
    parser.add_argument("--start", type=float, required=True, help="Monotonic time of round zero")
    return parser.parse_args(argv)


def main():
    options = parse_args()
    # A plain flag, not an Event: setting an Event from a handler can deadlock
    # when the signal interrupts this same thread inside Event.wait().
    stopped = []
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stopped.append(True))
    lock = threading.Lock()

    def record(mechanism, sequence, scheduled):
        row = dict(probe(options, mechanism, sequence), scheduled=scheduled)
        with lock:
            print(json.dumps(row), flush=True)

    # A DNS probe can last two timeouts. Size the pool so that rounds never queue.
    workers = 2 * (int(2 * options.timeout / options.interval) + 4)
    sequence = 0
    with ThreadPoolExecutor(workers) as pool:
        while True:
            scheduled = options.start + sequence * options.interval
            time.sleep(max(0, scheduled - time.monotonic()))
            if stopped:
                break
            for mechanism in ("dns", "anycast"):
                pool.submit(record, mechanism, sequence, scheduled)
            sequence += 1


if __name__ == "__main__":
    sys.exit(main())
