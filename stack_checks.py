"""End-to-end assertions for a live CDN lab, with optional provider-isolation checks during withdrawal."""
import ipaddress
import json
import time
from uuid import uuid4

from node_command import run


def expect(condition, message):
    if not condition:
        raise RuntimeError(message)


def eventually(probe, expected, timeout=45):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            last = probe()
        except RuntimeError as error:
            last = str(error)
        if last == expected:
            return
        time.sleep(0.5)
    raise RuntimeError(f"Expected {expected!r}, last observed {last!r}")


class Client:
    def __init__(self, lab, name):
        self.node = lab.nodes[name]
        self.address = lab.model.routers[name].get("client_ip", lab.model.router_ids[name])
        self.resolver = lab.model.router_ids[lab.stack.resolver]
        self.port = lab.port

    def lookup(self, hostname, tcp=False):
        args = ["dig", "+short", "+tries=1", "+time=2", "-b", self.address,
                "@" + self.resolver, hostname, "A"]
        if tcp:
            args.append("+tcp")
        return run(self.node, *args).strip()

    def fetch(self, hostname, address, path):
        # --resolve preserves the HTTP Host field and pins this request to the
        # exact DNS answer under test. Fresh curl processes avoid client caching.
        output = run(self.node, "curl", "--noproxy", "*", "--fail", "--silent",
                     "--show-error", "--max-time", "3", "--interface", self.address,
                     "--resolve", f"{hostname}:{self.port}:{address}", "-i",
                     f"http://{hostname}:{self.port}/{path}")
        headers, body = output.replace("\r\n", "\n").split("\n\n", 1)
        fields = {}
        for header in headers.splitlines()[1:]:
            key, _, value = header.partition(":")
            fields[key.lower()] = value.strip()
        return fields["x-cdn-site"], fields["x-cache"], fields["x-cdn-provider"], body.strip()


def check_stack(lab):
    stack = lab.stack
    clients = {node: Client(lab, node) for node, router in lab.model.routers.items()
               if router.get("role") == "client"}
    expect(bool(clients), "Configure a client to check object delivery")
    observations = []
    for provider, spec in stack.providers.items():
        name = "cdn." + spec["zone"]
        sites = stack.sites(provider)
        for node, client in clients.items():
            source = ipaddress.IPv4Address(client.address if stack.ecs else client.resolver)
            rules = sorted(spec["mappings"], key=lambda net: ipaddress.IPv4Network(net).prefixlen,
                           reverse=True)
            site = next((spec["mappings"][net] for net in rules if source in ipaddress.IPv4Network(net)),
                        spec["default_site"])
            address = sites[site]
            eventually(lambda: client.lookup(name), address, timeout=max(45, stack.ttl + 10))
            expect(client.lookup(name, tcp=True) == address, f"{node}: TCP lookup differed")
            path = "object.txt?trial=" + uuid4().hex
            origin_log = lab.directory / spec["origin"] / "access.log"
            for status in ("MISS", "HIT"):
                result = client.fetch(name, address, path)
                expect(result == (site, status, provider, provider), f"{node}: {result}")
            count = origin_log.read_text(errors="replace").count("GET /" + path + " ")
            expect(count == 1, f"{node}: origin received {count} requests for one cold/warm pair")
            any_name = "any." + spec["zone"]
            any_ip = spec["anycast"].split("/")[0]
            expect(client.lookup(any_name) == any_ip, f"{node}: incorrect anycast address")
            serving, _, received_provider, body = client.fetch(any_name, any_ip, path)
            expect(serving in sites and received_provider == body == provider, "Cross-provider delivery")
            planned = spec.get("expected_catchment", {}).get(node)
            if planned:
                expect(serving == planned, f"{node}: expected anycast {planned}, reached {serving}")
            observations.append(dict(client=node, provider=provider, dns=site, anycast=serving))
    lab.assert_alive()
    output = json.dumps(observations, indent=2)
    (lab.directory / "catchments.json").write_text(output + "\n")
    print(output)
    if "withdrawal_check" in lab.model.config["cdn"]:
        check_withdrawal(lab, clients, **lab.model.config["cdn"]["withdrawal_check"])
    print("PASS: live CDN checks", flush=True)


def check_withdrawal(lab, clients, provider, control, client, failed, fallback):
    probe = clients[client]
    spec = lab.stack.providers[provider]
    sites = lab.stack.sites(provider)
    control_spec = lab.stack.providers[control]
    prefix = spec["anycast"]
    shared = prefix.split("/")[0]

    def withdraw(site):
        args = ["vtysh", "--vty_socket", str(lab.directory / site)]
        for command in ["configure terminal", f"router bgp {lab.model.routers[site]['asn']}",
                        "address-family ipv4 unicast", "no network " + prefix]:
            args.extend(["-c", command])
        run(lab.nodes[site], *args)

    def anycast_site():
        return probe.fetch("any." + spec["zone"], shared, "object.txt")[0]

    expect(anycast_site() == failed, "Unexpected pre-withdrawal catchment")
    withdraw(failed)
    eventually(anycast_site, fallback)
    # Independent failure mechanisms: withdrawing only the shared prefix leaves
    # the unicast HTTP edge healthy. Stopping that edge triggers DNS failover.
    lab.stack.edges[failed].terminate()
    lab.stack.edges[failed].wait(timeout=10)
    eventually(lambda: probe.lookup("cdn." + spec["zone"]), sites[fallback],
               timeout=lab.stack.ttl + 45)
    expect(probe.fetch("cdn." + spec["zone"], sites[fallback], "object.txt")[3] == provider,
           "Fallback edge failed to deliver the object")
    for site in sites:
        if site != failed:
            withdraw(site)

    def routes():
        return json.loads(run(probe.node, "ip", "-j", "route", "show", "exact", prefix))

    eventually(routes, [])
    name = "any." + control_spec["zone"]
    control_ip = probe.lookup(name)
    expect(control_ip == control_spec["anycast"].split("/")[0], "Control DNS changed")
    result = probe.fetch(name, control_ip, "object.txt")
    expect(result[2:] == (control, control), "Control provider lost delivery")
