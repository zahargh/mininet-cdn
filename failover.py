#!/usr/bin/env python3
"""Induce one failover on a fresh lab and measure it from every client."""
import argparse
import json
import os
import platform
import random
import re
import signal
import subprocess
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from failover_analysis import analyze
from lab import main as launch
from node_command import run
from stack_checks import Client, eventually

ROOT = Path(__file__).resolve().parent
SCENARIOS = {
    "withdraw": "The site stops announcing the anycast prefix. Its server stays up.",
    "crash": "The edge server is killed. BGP keeps announcing the site.",
    "crash-monitor": "The edge server is killed. A local health monitor withdraws the route.",
    "link-down": "Every link of the site goes down, so both ends lose carrier.",
    "link-silent": "Every link of the site drops all packets while it stays up.",
    "flap": "The site repeatedly withdraws and announces the anycast prefix.",
    "multipath": "Nothing fails. Every router starts to balance connections over equally good BGP paths.",
}


class Timeline:
    """Thread-safe event list. All times are CLOCK_MONOTONIC."""

    def __init__(self):
        self.events = []
        self.lock = threading.Lock()

    def add(self, kind, when=None, **fields):
        event = dict(kind=kind, time=time.monotonic() if when is None else when, **fields)
        with self.lock:
            self.events.append(event)
        print("event", json.dumps(event), flush=True)

    def ordered(self):
        with self.lock:
            return sorted(self.events, key=lambda event: event["time"])


class Watcher:
    """Hand each output line of a long-lived node process to a callback."""

    def __init__(self, node, command, handle):
        self.name = f"{node.name}: {command[:3]}"
        self.process = node.popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.error = None
        self.thread = threading.Thread(target=self.read, args=(handle,), daemon=True)
        self.thread.start()

    def read(self, handle):
        try:
            for line in self.process.stdout:
                handle(line.decode(errors="replace").strip(), time.monotonic())
        except Exception as error:  # Reported by stop() in the main thread.
            self.error = error

    def stop(self):
        exited = self.process.poll() is not None
        if not exited:
            self.process.terminate()
        self.process.wait(timeout=10)
        self.thread.join(timeout=10)
        if self.error or exited:
            detail = self.error or self.process.stderr.read().decode(errors="replace")
            raise RuntimeError(f"Watcher failed ({self.name}): {detail}")


class Injector:
    def __init__(self, lab, provider, site, timeline):
        self.lab, self.site, self.timeline = lab, site, timeline
        self.node = lab.nodes.get(site)
        self.prefix = lab.stack.providers[provider]["anycast"]
        self.killed = set()
        # Withdrawals can come from the scenario and from the monitor thread.
        self.lock = threading.Lock()

    def announce(self, enabled):
        command = ("" if enabled else "no ") + "network " + self.prefix
        args = ["vtysh", "--vty_socket", str(self.lab.directory / self.site)]
        for line in ("configure terminal", f"router bgp {self.lab.model.routers[self.site]['asn']}",
                     "address-family ipv4 unicast", command):
            args.extend(["-c", line])
        with self.lock:
            self.timeline.add("announce" if enabled else "withdraw", site=self.site)
            run(self.node, *args)

    def links(self):
        """Yield both interfaces of each link attached to the site."""
        for interface in self.node.intfList():
            if interface.link:
                for end in (interface.link.intf1, interface.link.intf2):
                    yield end.node, str(end)

    def carrier(self, state):
        for node, name in self.links():
            if node is self.node:
                run(node, "ip", "link", "set", "dev", name, state)

    def blackhole(self, enabled):
        for node, name in self.links():
            if enabled:
                run(node, "tc", "qdisc", "add", "dev", name, "ingress")
                run(node, "tc", "filter", "add", "dev", name, "parent", "ffff:",
                    "protocol", "all", "prio", "1", "matchall", "action", "drop")
            else:
                run(node, "tc", "qdisc", "del", "dev", name, "ingress")

    def crash(self):
        # Kill the whole group. Killing only the master would leave a worker serving.
        process = self.lab.stack.edges[self.site]
        self.killed.add(process)
        os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=10)

    def restart(self):
        command = next(command for node, command in self.lab.stack.services if node == self.site)
        self.lab.stack.edges[self.site] = self.lab.start_process(self.site, command, "service-restart.log")

    def multipath(self, enabled):
        """Let paths of equal length share traffic, hashed per connection (addresses and ports)."""
        for name, node in self.lab.nodes.items():
            run(node, "sysctl", "-qw", f"net.ipv4.fib_multipath_hash_policy={int(enabled)}")
            run(node, "vtysh", "--vty_socket", str(self.lab.directory / name), "-c", "configure terminal",
                "-c", f"router bgp {self.lab.model.routers[name]['asn']}",
                "-c", ("" if enabled else "no ") + "bgp bestpath as-path multipath-relax")

    def fail(self, scenario):
        self.timeline.add("failure", site=self.site, scenario=scenario)
        {"withdraw": lambda: self.announce(False), "flap": lambda: self.announce(False),
         "crash": self.crash, "crash-monitor": self.crash,
         "link-down": lambda: self.carrier("down"), "link-silent": lambda: self.blackhole(True),
         "multipath": lambda: self.multipath(True)}[scenario]()

    def restore(self, scenario):
        self.timeline.add("restore", site=self.site, scenario=scenario)
        # The monitor announces the route again once the server is healthy.
        {"withdraw": lambda: self.announce(True), "flap": lambda: self.announce(True),
         "crash": self.restart, "crash-monitor": self.restart,
         "link-down": lambda: self.carrier("up"), "link-silent": lambda: self.blackhole(False),
         "multipath": lambda: self.multipath(False)}[scenario]()

    def assert_alive(self):
        """Any daemon that died on its own, such as PowerDNS, invalidates the run."""
        dead = [process.args for process in self.lab.processes
                if process.poll() is not None and process not in self.killed]
        if dead:
            raise RuntimeError(f"Lab processes exited during the run: {dead}")


def clients_of(lab):
    return {name: Client(lab, name) for name, router in lab.model.routers.items()
            if router.get("role") == "client"}


def baseline_sites(lab, clients, provider):
    """Wait until both mechanisms deliver, then return each client's serving sites."""
    spec = lab.stack.providers[provider]
    sites, zone = lab.stack.sites(provider), spec["zone"]
    shared = spec["anycast"].split("/")[0]
    found = {}
    for name, client in clients.items():
        eventually(lambda: client.lookup("cdn." + zone) in sites.values(), True)
        eventually(lambda: client.fetch("any." + zone, shared, "object.txt")[2], provider)
        address = client.lookup("cdn." + zone)
        found[name] = dict(
            dns=client.fetch("cdn." + zone, address, "object.txt")[0],
            anycast=client.fetch("any." + zone, shared, "object.txt")[0])
    return found


def best_paths(lab, clients, prefix):
    """Record the selected route and every alternative that FRR holds."""
    result = {}
    for name in clients:
        table = json.loads(lab.vty(name, f"show bgp ipv4 unicast {prefix} json"))
        result[name] = [dict(selected=bool(path.get("bestpath", {}).get("overall")),
                             multipath=bool(path.get("multipath")),
                             as_path=path.get("aspath", {}).get("string"),
                             local_pref=path.get("locPrf", path.get("localpref")),
                             next_hop=next((hop.get("ip") for hop in path.get("nexthops", [])), None))
                        for path in table.get("paths", [])]
    return result


def updates_received(lab):
    total = 0
    for name in lab.nodes:
        for peer in json.loads(lab.vty(name, "show bgp neighbors json")).values():
            if isinstance(peer, dict):
                total += peer.get("messageStats", {}).get("updatesRecv", 0)
    return total


def route_handler(timeline, name, address):
    last = [None]

    def handle(line, when):
        words = line.split()
        deleted = bool(words) and words[0] == "Deleted"
        words = words[1:] if deleted else words
        if not words or words[0].removesuffix("/32") != address:
            return
        # A balanced route lists several next hops.
        hops = [after for word, after in zip(words, words[1:]) if word == "via"]
        gateway = None if deleted or not hops else ",".join(sorted(hops))
        if gateway != last[0] or gateway is None:
            timeline.add("route", when, node=name, next_hop=gateway)
        last[0] = gateway
    return handle


def versions():
    found = dict(kernel=platform.release(), python=platform.python_version(), cpus=os.cpu_count())
    for name, command in dict(frr=["/usr/lib/frr/bgpd", "--version"], pdns=["pdns_server", "--version"],
                              unbound=["unbound", "-V"], nginx=["nginx", "-v"], mininet=["mn", "--version"]).items():
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=10)
            number = re.search(r"\d+\.\d+(\.\d+)*", result.stdout + result.stderr)
            found[name] = number[0] if number else None
        except OSError:
            found[name] = None
    return found


def pause(injector, seconds):
    deadline = time.monotonic() + seconds
    while (remaining := deadline - time.monotonic()) > 0:
        injector.assert_alive()
        time.sleep(min(1, remaining))


def experiment(lab, args, output):
    provider = args.provider
    spec = lab.stack.providers[provider]
    sites, zone = lab.stack.sites(provider), spec["zone"]
    shared = spec["anycast"].split("/")[0]
    clients = clients_of(lab)
    homes = baseline_sites(lab, clients, provider)
    # By default fail the site that serves the most clients, so there is something to measure.
    popular = Counter(site for home in homes.values() for site in home.values())
    site = args.site or min(popular, key=lambda name: (-popular[name], name))
    if site not in sites:
        raise ValueError(f"Choose a site from {sorted(sites)}")
    if args.scenario == "multipath":
        site = None
    print("Baseline", json.dumps(homes), "failing", site, flush=True)

    timeline = Timeline()
    injector = Injector(lab, provider, site, timeline)
    # Vary the age of the cached DNS answer at the failure. A fixed baseline
    # length would test the same remaining TTL in every repetition.
    jitter = random.Random(args.seed).uniform(0, lab.stack.ttl)
    baseline = args.baseline + jitter
    settings = dict(scenario=args.scenario, site=site, sites=sorted(sites), provider=provider,
                    ttl=lab.stack.ttl, interval=args.interval, timeout=args.timeout, seed=args.seed,
                    baseline_s=round(baseline, 3), observe_s=args.observe,
                    restore_after_s=args.restore_after, timers=lab.model.config["timers"],
                    flap=dict(cycles=args.cycles, period_s=args.period) if args.scenario == "flap" else None,
                    topology=args.config.name, homes=homes, versions=versions(), load_before=os.getloadavg())
    paths = dict(before=best_paths(lab, clients, spec["anycast"]))
    updates = updates_received(lab)

    watchers, probes = [], []
    authority = lab.model.router_ids[lab.stack.authority]

    def health(line, _):
        change = json.loads(line)
        timeline.add("repaired" if change["healthy"] else "detected", change["time"], site=site)
        injector.announce(change["healthy"])

    def steering(name):
        def handle(line, _):
            change = json.loads(line)
            # The first line is the healthy answer. It precedes the failure and is ignored there.
            timeline.add("authority", change["time"], client=name, address=change["address"])
        return handle

    try:
        # A client with one upstream keeps its next hop, so watch every router.
        for name, node in lab.nodes.items():
            watchers.append(Watcher(node, ["ip", "-o", "monitor", "route"], route_handler(timeline, name, shared)))
        for name, client in clients.items():
            watchers.append(Watcher(lab.nodes[lab.stack.authority], [
                sys.executable, str(ROOT / "failover_watch.py"), "authority", "--source", authority,
                "--server", authority, "--hostname", "cdn." + zone, "--subnet", client.address], steering(name)))
        if args.scenario == "crash-monitor":
            watchers.append(Watcher(lab.nodes[site], [
                sys.executable, str(ROOT / "failover_watch.py"), "health", "--source", sites[site],
                "--server", sites[site], "--hostname", "cdn." + zone, "--port", str(lab.port),
                "--interval", "1", "--failures", "3"], health))
        start = time.monotonic() + 2
        for name, client in clients.items():
            with (output / f"probe-{name}.jsonl").open("wb") as rows, (output / f"probe-{name}.log").open("wb") as log:
                probes.append(client.node.popen([
                    sys.executable, str(ROOT / "failover_probe.py"), "--client", name,
                    "--source", client.address, "--resolver", client.resolver, "--port", str(lab.port),
                    "--dns-name", "cdn." + zone, "--anycast-name", "any." + zone,
                    "--anycast-address", shared, "--expect", provider, "--start", repr(start),
                    "--interval", str(args.interval), "--timeout", str(args.timeout)],
                    stdout=rows, stderr=log))
        pause(injector, start - time.monotonic() + baseline)

        injector.fail(args.scenario)
        if args.scenario == "flap":
            for cycle in range(args.cycles):
                if cycle:
                    injector.announce(False)
                pause(injector, args.period)
                injector.restore("flap")
                pause(injector, args.period)
        elif args.restore_after is not None:
            pause(injector, args.restore_after)
            injector.restore(args.scenario)
        pause(injector, args.observe)
        if any(process.poll() is not None for process in probes):
            raise RuntimeError(f"A probe exited early. See probe-*.log in {output}")
    finally:
        for process in probes:
            if process.poll() is None:
                process.terminate()
        problems = []
        for process in probes:
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                problems.append(f"Probe did not stop: {process.args}")
        for watcher in watchers:
            try:
                watcher.stop()
            except RuntimeError as error:
                problems.append(str(error))
    if problems:
        raise RuntimeError("; ".join(problems))
    injector.assert_alive()
    timeline.add("bgp-updates", count=updates_received(lab) - updates)
    paths["after"] = best_paths(lab, clients, spec["anycast"])
    settings["load_after"] = os.getloadavg()

    rows = [json.loads(line) for name in clients
            for line in (output / f"probe-{name}.jsonl").read_text().splitlines()]
    events = timeline.ordered()
    result = analyze(rows, events, settings)
    result["paths"] = paths
    (output / "events.jsonl").write_text("".join(json.dumps(event) + "\n" for event in events))
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    for mechanism, report in result["mechanisms"].items():
        print(mechanism, json.dumps({key: report[key] for key in (
            "requests", "failed", "recovery_s", "stable_s", "classifications", "rtt_ms")}), flush=True)
    print("control", json.dumps(result["control"]), flush=True)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog="\n".join(f"{name:14} {text}" for name, text in SCENARIOS.items()))
    parser.add_argument("--scenario", choices=SCENARIOS, required=True)
    parser.add_argument("--output", type=Path, required=True, help="New directory for raw rows, events and results")
    parser.add_argument("--config", type=Path, default=ROOT / "topology.stack.json")
    parser.add_argument("--provider", default="alpha")
    parser.add_argument("--site", help="Site to fail (default: the one serving the most clients)")
    parser.add_argument("--ttl", type=int, default=20)
    parser.add_argument("--interval", type=float, default=0.25)
    parser.add_argument("--timeout", type=float, default=1.0, help="Per-probe limit for DNS and for HTTP")
    parser.add_argument("--baseline", type=float, default=10, help="Minimum healthy seconds before the failure")
    parser.add_argument("--observe", type=float, help="Seconds after the last injection (default: TTL + 15)")
    parser.add_argument("--restore-after", type=float, help="Repair the site after this many seconds")
    parser.add_argument("--cycles", type=int, default=4)
    parser.add_argument("--period", type=float, default=5, help="Seconds down and seconds up in each flap cycle")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--convergence-timeout", type=float, default=90)
    args = parser.parse_args(argv)
    if args.observe is None:
        args.observe = args.ttl + 15
    positive = (args.ttl, args.interval, args.timeout, args.baseline, args.observe, args.cycles, args.period)
    if min(positive) <= 0 or (args.restore_after is not None and args.restore_after <= 0):
        parser.error("Use positive times and counts")
    if args.scenario == "flap" and args.restore_after is not None:
        parser.error("flap already restores the route")
    return args


def main(argv=None):
    args = parse_args(argv)
    config = json.loads(args.config.read_text())
    config["cdn"]["ttl"] = args.ttl
    # DNS failover needs PowerDNS health checks. This run injects its own failures.
    config["cdn"]["health_checks"] = True
    config["cdn"].pop("withdrawal_check", None)
    args.output.mkdir(parents=True)
    with TemporaryDirectory() as folder:
        path = Path(folder) / args.config.name
        path.write_text(json.dumps(config))
        launch(["--config", str(path), "--timeout", str(args.convergence_timeout)],
               demonstration=lambda lab: experiment(lab, args, args.output.resolve()))


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, KeyError, OSError) as error:
        sys.exit(f"Error: {error}")
