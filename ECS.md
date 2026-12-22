# ECS and edge cache experiments

Use the Linux Mininet setup in README.md. Each command starts a fresh lab.
Keep topology, TTL and client order fixed when comparing runs.

    sudo python3 ecs_experiment.py --no-ecs
    sudo python3 ecs_experiment.py --bits 16
    sudo python3 ecs_experiment.py --bits 24 --wait-ttl --edges
    sudo python3 ecs_experiment.py --bits 32
    sudo python3 ecs_experiment.py --bits 24 --clients ispir1

The last run sends explicit ECS only for ispir1. Others request privacy via
IPv4 /0. This differs from globally disabling the subnetcache module.
The runner sets the Unbound cap in a temporary config. For normal lab.py
runs, cdn.ecs_bits defaults to 24 and accepts integers 1 through 32.

Inspect ecs.jsonl in the printed runtime directory. At /16 the supplied
clients share a prefix. At /24 the two Iranian clients share one, and
at /32 each has its own. Compare requested_prefix, response_prefix,
scope and site. A null scope means dig did not show an ECS response.
A coarse prefix may select the default site. Do not assume a site change.

First and repeat are request order, not verified DNS misses or hits.
Clients may share cached answers. Compare remaining_ttl and lookup_ms
(includes dig startup). --wait-ttl adds a pass after TTL + 1 seconds.
To confirm forwarding, capture port 53 on the authority in its namespace.
Use --observe to count upstream A queries automatically.

--edges pins HTTP directly to each unicast edge using one unique URL per
provider. The first client requests it twice per edge. Each independent
Nginx cache must return MISS then HIT. A mismatch stops the experiment.
No cache replication, routing changes or failure injection are involved.

Offline tests use simulated HTTP responses.

    python3 -m unittest test_ecs_experiment

## Ubuntu batch

Follow TESTING.md for the Mininet prerequisites. Additionally install
tcpdump python3-scapy python3-dnspython. Run sudo python3 run_zahra.py
on a dedicated VM. Use python3 run_zahra.py --list for the matrix.
The summary reports process exit status. Inspect the observations separately.

In ecs.jsonl compare ispir1 and ispir2 at /24 and /32. Check wire_prefixes
and wire_scopes for the resolver side, response_prefix and scope for the
client side. A zero authority_queries count means no matching upstream A
query in the successful dig window. Check capture.log for drops before
inferring reuse. Capture requires UDP DNS and aborts on TCP.
For --change, a separate trial A record switches sites using a live BIND
backend reload. Direct probes verify both answers outside the measurement
windows. Compare before, after_change, near_expiry and after_expiry.
Only the generated runtime zone changes. TTL trials use one client.

Run sudo python3 run_zahra.py --repeat 3 for one offline suite and three
rounds of 19 live cases. Each live case launches a fresh lab. Keep the VM
awake. Check summary.txt before using statistics.json. Each metric includes
successful runs only, with sample count, raw values, mean and sample standard
deviation (null for one run). DNS latency is averaged within phase per run.
The unchanged-content case expects MISS, HIT, REVALIDATED, HIT on each edge
and one origin HTTP 304 per edge. DNS changes require captured upstream
queries and responses both before the change and after expiry.
