#!/usr/bin/env python3
"""Report control-plane state changes from inside a node, one JSON line per change.

authority: poll the authoritative server for the answer given to one client subnet.
health:    poll the local edge over HTTP and report it down after repeated failures.
"""
import argparse
import json
import struct
import time

from failover_probe import fetch, resolve


def threshold(outcomes, needed):
    """Yield True or False when `needed` consecutive outcomes confirm a new state."""
    state, streak = True, 0
    for healthy in outcomes:
        streak = 0 if healthy == state else streak + 1
        if streak == needed:
            state, streak = healthy, 0
            yield state


def poll(probe, interval):
    while True:
        begun = time.monotonic()
        try:
            yield probe()
        except (OSError, ValueError, IndexError, struct.error):
            yield None
        time.sleep(max(0, begun + interval - time.monotonic()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("authority", "health"))
    parser.add_argument("--source", required=True)
    parser.add_argument("--server", required=True, help="Authority or edge address")
    parser.add_argument("--hostname", required=True)
    parser.add_argument("--subnet", help="Client address to send as an ECS /24")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--interval", type=float, default=0.25)
    parser.add_argument("--timeout", type=float, default=1.0)
    parser.add_argument("--failures", type=int, default=3)
    args = parser.parse_args()

    if args.mode == "health":
        checks = poll(lambda: fetch(args.source, args.server, args.port, args.hostname,
                                    "object.txt", args.timeout)[2][0] == 200, args.interval)
        for state in threshold(map(bool, checks), args.failures):
            print(json.dumps(dict(time=time.monotonic(), healthy=state)), flush=True)
        return
    last = object()
    for answer in poll(lambda: resolve(args.source, args.server, args.hostname, 1, args.timeout,
                                       args.subnet)[0], args.interval):
        if answer != last:
            print(json.dumps(dict(time=time.monotonic(), address=answer)), flush=True)
            last = answer


if __name__ == "__main__":
    main()
