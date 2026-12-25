# Induced failovers and their measurement

One command breaks a CDN site on a fresh lab and measures the effect from every
client, over DNS steering and anycast at the same time. Use the Linux setup in
TESTING.md. Charts also need python3-matplotlib.

    sudo python3 failover.py --scenario link-silent --output results/one
    sudo python3 run_failover.py --output results/matrix --repeat 3
    sudo python3 run_failover.py --output results/real --ttls 20 -- --config topology.real.json --site sin
    python3 run_failover.py --list
    python3 failover_report.py results/matrix

## Scenarios

| Scenario | What is injected | What it isolates |
| --- | --- | --- |
| withdraw | The site stops announcing the anycast prefix. Its server stays up. | BGP reconvergence alone. DNS clients should not notice. |
| crash | The whole NGINX process group is killed. BGP keeps announcing. | Anycast has no failure signal. DNS relies on PowerDNS health checks. |
| crash-monitor | As crash, plus a monitor on the site that withdraws the route after three failed checks, one second apart. | Cost of detection against cost of withdrawal. |
| link-down | Every link of the site is set down, so both ends lose carrier. | Fast session teardown. |
| link-silent | Every link of the site drops all packets while it stays up. | Detection by the BGP hold timer (9 s here). |
| flap | The site withdraws and announces the prefix in cycles. | Flipping caused by an unstable route. |
| multipath | Nothing fails. Every router starts to balance connections over BGP paths of equal length. | Flipping caused by load balancing. |

By default the site serving the most clients fails. Choose another with
`--site`. Add `--restore-after` to repair it and observe the return. Use
`--config` for another topology. TTL, probe cadence and flap timing are options.

## Measurement

`failover_probe.py` runs once per client for the whole experiment. Every 0.25 s
it sends one request per mechanism. A DNS probe asks Unbound and then fetches the
object from the returned address. An anycast probe fetches it from the shared
address. A probe succeeds only if the complete expected object arrives within the
limit. `X-CDN-Site` identifies the serving site. RTT is the TCP connect time.
Clients do not cache DNS answers, so staleness comes from the resolver.

`failover.py` records these on the same monotonic clock:

- the injection, and the monitor's detection and withdrawal;
- when the authority first gives another answer for each client subnet;
- every kernel route change for the anycast prefix on every router;
- BGP UPDATE messages received by all routers, and FRR's paths before and after.

The time of the failure is shifted by a random part of one TTL, set by `--seed`.
Otherwise the cached answer would have the same age in every repetition.

## Definitions

**Recovery** follows PROJECT_PROPOSAL.md: at least 95% of clients receive a valid
object for three consecutive rounds. The search starts at the first bad round,
because probes can still succeed for a moment after a failure.

**Trace classes** adapt the idea of anycast flipping. A reversal returns to the
site used just before the current one.

| Class | Meaning |
| --- | --- |
| stable | One site throughout. Lost requests alone do not change this. |
| single_failover | One change of site. |
| failover_and_return | A, B, A: one failure and one repair. Not a flap. |
| flapping | Two reversals, or four changes, within 30 s. |
| multi_step | Several changes that do not meet the flapping rule. |
| unavailable | No successful request in the last 5 s. |

The thresholds are choices for this lab, not values taken from a paper.

**Flipping metrics** give a second view, inspired by Zhang et al., *Characterizing
Anycast Flipping: Prevalence and Impact* (2025, doi 10.1007/978-3-031-85960-1_15).
For connections after the event the report gives the share that misses the client's
most used site, the mean time between changes, and the RTT gap between the
slowest and fastest site it used. As in their CDN experiment, a client is flipping when that share
exceeds 10%. The share ignores order, so a slow failover can look like flipping.
The trace classes above keep the order and separate the two.

This is not a reproduction of that study. It observes flipping on the Internet and
names load balancing and BGP multipath as likely causes. Here each cause is switched
on alone, on a known topology, so its effect can be measured directly.

## Output

Each run directory holds `probe-CLIENT.jsonl`, `events.jsonl` and `result.json`.
The report command recomputes all metrics from the raw rows and writes
`REPORT.md`, `runs.csv`, `clients.csv` and `charts/`.

## Limits

- A run is rejected if a lab daemon exits by itself. PowerDNS must stay alive with
  health checks on, since DNS failover depends on them.
- `--jobs` overlaps several labs in separate network namespaces. Compare the
  probe lag and the healthy RTT in the report with a run using one job.
- Equal BGP paths are separated by FRR's tie-breakers, which can depend on
  arrival order. The fallback site can differ between runs of one scenario.
- Overload is not covered. An overloaded edge stays reachable here.
- multipath balances only BGP paths of equal length and equal policy, per
  connection. Whether any client flips depends on the topology.
