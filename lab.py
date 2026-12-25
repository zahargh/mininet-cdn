#!/usr/bin/env python3
"""Pure Mininet namespaces with one zebra/bgpd pair per router."""

import argparse
import ipaddress
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from model import Model
from cdn_stack import CDNStack
from delivery import DEFAULT_THRESHOLD, MODES
from experiments import prepare_plan, run_plan
from node_command import run


class Lab:
    def __init__(self, model, directory, frr_bin, port, ecs=True, delivery_mode="mixed", dns_threshold_bytes=DEFAULT_THRESHOLD):
        self.model = model
        self.directory = Path(directory)
        self.frr_bin = Path(frr_bin)
        self.port = port
        self.stack = CDNStack(model, directory, port, ecs, delivery_mode, dns_threshold_bytes)
        self.net = None
        self.nodes = {}
        self.processes = []

    def start_process(self, name, command, logfile):
        with (self.directory / name / logfile).open("wb") as log:
            process = self.nodes[name].popen(command, stdout=log, stderr=subprocess.STDOUT)
        self.processes.append(process)
        return process

    def assert_alive(self):
        if any(process.poll() is not None for process in self.processes):
            raise RuntimeError(f"A lab process exited; inspect logs in {self.directory}")

    def start(self):
        import pwd
        from mininet.link import TCLink
        from mininet.net import Mininet

        self.model.write_configs(self.directory)
        account = pwd.getpwnam("frr")
        self.net = Mininet(controller=None, build=False, link=TCLink)
        for name in self.model.routers:
            self.nodes[name] = self.net.addHost(name, ip=None)
            router_dir = self.directory / name
            os.chown(router_dir, account.pw_uid, account.pw_gid)
            router_dir.chmod(0o755)
        for link in self.model.links:
            self.net.addLink(
                self.nodes[link["a"]], self.nodes[link["b"]],
                params1={"ip": link["a_ip"] + "/30"},
                params2={"ip": link["b_ip"] + "/30"},
                delay=f"{link['delay_ms']}ms", bw=link["bw_mbps"],
                loss=link["loss_pct"], use_htb=True,
            )
        self.net.build()
        self.net.start()
        for name, node in self.nodes.items():
            run(node, "ip", "link", "set", "lo", "up")
            run(node, "sysctl", "-qw", "net.ipv4.ip_forward=1")
            for interface in ["all", "default", "lo"] + [str(intf) for intf in node.intfList()]:
                run(node, "sysctl", "-qw", f"net.ipv4.conf.{interface}.rp_filter=0")
            for prefix in self.model.origins[name]:
                run(node, "ip", "address", "add", prefix, "dev", "lo")
            self.start_daemon(name, "zebra")
        self.wait_sockets("zebra.vty")
        self.wait_sockets("zserv.api")
        for name in self.nodes:
            self.start_daemon(name, "bgpd")
        self.wait_sockets("bgpd.vty")
    def start_daemon(self, name, daemon):
        directory = self.directory / name
        self.start_process(name, [
            str(self.frr_bin / daemon), "-f", str(directory / f"{daemon}.conf"),
            "-i", str(directory / f"{daemon}.pid"), "-z", str(directory / "zserv.api"),
            "--vty_socket", str(directory), "-P", "0",
        ], f"{daemon}.log")

    def wait_sockets(self, filename):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            self.assert_alive()
            if all((self.directory / name / filename).exists() for name in self.nodes):
                return
            time.sleep(0.1)
        raise RuntimeError(f"Timed out waiting for {filename}; inspect {self.directory}")

    def vty(self, name, command):
        return run(self.nodes[name], "vtysh", "--vty_socket", str(self.directory / name), "-c", command)

    def required_prefixes(self, name):
        asn = self.model.routers[name]["asn"]
        return {prefix for origin, prefixes in self.model.origins.items()
                if origin == name or self.model.routers[origin]["asn"] != asn
                for prefix in prefixes}

    def wait_convergence(self, timeout):
        deadline = time.monotonic() + timeout
        pending = []
        while time.monotonic() < deadline:
            self.assert_alive()
            pending = []
            for name, node in self.nodes.items():
                summary = json.loads(self.vty(name, "show bgp ipv4 unicast summary json"))
                peers = summary.get("ipv4Unicast", summary).get("peers", {})
                expected = {neighbor["ip"] for neighbor in self.model.neighbors[name]}
                if not expected.issubset(peers) or any(peers[address].get("state") != "Established" for address in expected):
                    pending.append(name)
                    continue
                table = json.loads(self.vty(name, "show bgp ipv4 unicast json"))
                required = self.required_prefixes(name)
                kernel = {str(ipaddress.IPv4Network(route["dst"]))
                          for route in json.loads(run(node, "ip", "-j", "route", "show"))
                          if route.get("dst") not in (None, "default")}
                if not required.issubset(table.get("routes", {})) or not (required - set(self.model.origins[name])).issubset(kernel):
                    pending.append(name)
            if not pending:
                return
            time.sleep(0.5)
        raise RuntimeError(f"BGP did not converge within {timeout}s: {', '.join(pending)}")

    def stop(self):
        for process in reversed(self.processes):
            if process.poll() is None:
                process.terminate()
        for process in reversed(self.processes):
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        self.stack.remove_runtime_config()
        if self.net is not None:
            self.net.stop()


def main(argv=None, demonstration=None, apply_policy=True):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("topology.stack.json"))
    parser.add_argument("--generate", type=Path, metavar="DIRECTORY", help="Generate FRR configs without Linux/root/Mininet")
    parser.add_argument("--frr-bin", default="/usr/lib/frr")
    task = parser.add_mutually_exclusive_group()
    task.add_argument("--check", action="store_true", help="Check live DNS, HTTP and catchments; exercise withdrawal when configured")
    task.add_argument("--workload", choices=("wikimedia", "sizes"), help="Replay the bundled trace or test file sizes")
    task.add_argument("--wikimedia", type=Path, metavar="FILE", help="Replay a different Wikimedia 2019 TSV or .gz")
    parser.add_argument("--limit", type=int, help="Only run the first N requests of a workload")
    parser.add_argument("--timeout", type=float, default=90)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--no-ecs", action="store_true", help="Disable ECS in the CDN profile")
    parser.add_argument("--delivery-mode", choices=MODES, default="mixed",
                        help="Client object selection policy (default: mixed)")
    parser.add_argument("--dns-threshold-bytes", type=int, default=DEFAULT_THRESHOLD,
                        help="Mixed mode: sizes at or above this use DNS (default: 1048576)")
    args = parser.parse_args(argv)
    model = Model.load(args.config)
    if args.limit is not None and not (args.workload or args.wikimedia):
        parser.error("--limit requires --workload or --wikimedia")
    plan = prepare_plan(model, args) if args.workload or args.wikimedia else None

    if args.generate:
        model.write_configs(args.generate)
        if plan:
            (args.generate / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
        CDNStack(model, args.generate, args.port, not args.no_ecs,
                 args.delivery_mode, args.dns_threshold_bytes).render()
        print(f"Generated {len(model.routers)} routers in {args.generate}")
        return
    if not sys.platform.startswith("linux") or os.geteuid() != 0:
        parser.error("Run on Linux as root; --generate also works on Windows")
    if not 1 <= args.port <= 65535 or args.timeout <= 0:
        parser.error("Invalid port or timeout")
    binaries = ["ip", "tc", "sysctl", "vtysh", "curl", "ping", "pdns_server", "unbound", "nginx", "dig"]
    for binary in binaries:
        if not shutil.which(binary):
            parser.error(f"Missing executable: {binary}")
    for daemon in ("zebra", "bgpd"):
        if not (Path(args.frr_bin) / daemon).is_file():
            parser.error(f"Missing FRR daemon: {daemon}")
    directory = Path(tempfile.mkdtemp(prefix="cdn-", dir="/tmp"))
    directory.chmod(0o755)
    lab = Lab(model, directory, args.frr_bin, args.port, ecs=not args.no_ecs,
              delivery_mode=args.delivery_mode, dns_threshold_bytes=args.dns_threshold_bytes)
    print(f"Runtime configs, sockets, logs and results: {directory}", flush=True)
    if plan:
        (directory / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    try:
        lab.start()
        lab.wait_convergence(args.timeout)
        print("BGP converged. Source probes from the advertised loopback addresses.", flush=True)
        if apply_policy and model.latency_preference:
            from preference import apply_latency_policy
            apply_latency_policy(lab)
        lab.stack.start(lab)
        if demonstration:
            demonstration(lab)
        elif plan:
            run_plan(lab, plan["requests"])
        elif args.check:
            from stack_checks import check_stack
            check_stack(lab)
        else:
            from mininet.cli import CLI
            CLI(lab.net)
    finally:
        lab.stop()


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, KeyError, OSError) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
