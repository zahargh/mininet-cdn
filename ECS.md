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
The runner does not count upstream queries.

--edges pins HTTP directly to each unicast edge using one unique URL per
provider. The first client requests it twice per edge. Each independent
Nginx cache must return MISS then HIT. A mismatch stops the experiment.
No cache replication, routing changes or failure injection are involved.

Offline tests use simulated HTTP responses.

    python3 -m unittest test_ecs_experiment
