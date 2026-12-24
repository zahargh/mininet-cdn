# Failover report

35 live runs on `topology.real.json` with 18 clients and sites fra, ist, sin. Each client sent one DNS-steered and one anycast request every 0.25 s with a 1.0 s limit. Values are the median over runs, with the range in brackets. Times are seconds after the failure.

## Recovery

Recovery is the start of the first three consecutive rounds in which at least 95% of clients receive a valid object, counted after service first drops. Zero means service never dropped. Outage adds up the time below that level. A flap injects several failures and multipath none, so they have no single recovery time.

![Recovery time for each scenario](charts/recovery.png)

| Scenario | TTL | Runs | Failed site | DNS recovery (s) | Anycast recovery (s) | DNS outage (s) | Anycast outage (s) | DNS failed requests | Anycast failed requests |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| withdraw | 20 | 5 | sin | 0.0 | 0.3 (0.1 to 0.3) | 0.0 | 0.2 (0.1 to 0.2) | 0.0% | 0.2 (0.1 to 0.2)% |
| crash | 20 | 5 | sin | 12.8 (0.8 to 20.8) | not recovered | 12.8 (0.8 to 20.8) | not recovered | 12.0 (0.7 to 19.6)% | 54.9 (54.9 to 55.3)% |
| crash-monitor | 20 | 5 | sin | 19.7 (4.6 to 21.3) | 2.8 (2.4 to 3.0) | 19.7 (4.6 to 21.2) | 2.8 (2.4 to 3.0) | 18.5 (4.5 to 20.0)% | 4.5 (3.7 to 5.3)% |
| link-down | 20 | 5 | sin | 13.5 (1.1 to 20.5) | 0.3 (0.1 to 0.3) | 13.5 (1.0 to 20.5) | 0.3 (0.1 to 0.3) | 12.7 (0.9 to 19.4)% | 0.4 (0.2 to 0.4)% |
| link-silent | 20 | 5 | sin | 18.7 (5.1 to 21.3) | 8.5 (6.8 to 9.0) | 18.7 (5.1 to 21.2) | 8.5 (6.8 to 9.0) | 17.6 (4.9 to 19.8)% | 12.0 (10.4 to 14.1)% |
| flap | 20 | 5 | sin | - | - | 0.0 | 2.5 (2.1 to 2.8) | 0.0% | 0.5 (0.5 to 0.7)% |
| multipath | 20 | 5 | none | - | - | 0.0 | 0.0 (0.0 to 0.2) | 0.0% | 0.0 (0.0 to 0.1)% |

The failed share depends on how long each run was observed, so compare it only between rows with the same TTL.

### Causes of failed requests

| Scenario | TTL | Mechanism | Requests by cause, all runs |
| --- | --- | --- | --- |
| withdraw | 20 | Anycast | connection reset 16 |
| crash | 20 | DNS | connection refused 1416 |
| crash | 20 | Anycast | connection refused 7004, connection reset 18 |
| crash-monitor | 20 | DNS | connection refused 1920 |
| crash-monitor | 20 | Anycast | connection refused 546, connection reset 22 |
| link-down | 20 | DNS | network unreachable 1405, host unreachable 5 |
| link-down | 20 | Anycast | network unreachable 20, connection reset 18 |
| link-silent | 20 | DNS | network unreachable 991, no response 879 |
| link-silent | 20 | Anycast | no response 1554, connection reset 1 |
| flap | 20 | Anycast | connection reset 153, no response 2 |
| multipath | 20 | Anycast | connection reset 2 |

## Control plane

| Scenario | TTL | Monitor detects | Route withdrawn | Authority changes answer | First route change | Last route change | Routers that changed | BGP updates received |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| withdraw | 20 | none | 0.0 | none | 0.2 (0.2 to 0.2) | 0.3 (0.3 to 0.5) | a17547, a18106, a18403, a3356, a4657, a4788, a6805, a6939, a8717, a8866, a8881, a9930 | 28 (28 to 46) |
| crash | 20 | none | none | 1.9 (0.3 to 4.1) | none | none | none | 0 |
| crash-monitor | 20 | 2.5 (2.1 to 2.7) | 2.5 (2.1 to 2.7) | 3.2 (1.0 to 4.6) | 2.6 (2.3 to 2.9) | 2.9 (2.5 to 3.0) | a12735, a17547, a18106, a18403, a3356, a4657, a4788, a6805, a6939, a8717, a8866, a8881, a9121, a9930 | 28 (28 to 47) |
| link-down | 20 | none | none | 3.3 (1.0 to 4.7) | 0.1 (0.1 to 0.1) | 0.3 (0.2 to 0.3) | a17547, a18106, a18403, a3356, a4657, a4788, a6805, a6939, a8717, a8866, a8881, a9930 | 125 (125 to 143) |
| link-silent | 20 | none | none | 3.8 (2.2 to 5.7) | 7.1 (6.6 to 8.8) | 8.6 (6.8 to 9.0) | a17547, a18106, a18403, a4657, a4788, a6805, a6939, a8717, a8866, a8881, a9930 | 124 (119 to 125) |
| flap | 20 | none | 0.0 | none | 0.1 (0.1 to 0.2) | 35.6 (35.6 to 36.0) | a17547, a18106, a18403, a3356, a4657, a4788, a6805, a6939, a8717, a8866, a8881, a9930 | 216 (216 to 234) |
| multipath | 20 | none | none | none | 0.3 (0.3 to 0.4) | 0.9 (0.9 to 0.9) | a12735, a3356, a9121 | 0 |

## Client behavior

| Scenario | TTL | Mechanism | Client traces by class | Final site of affected clients | Mapping changes | RTT before (ms) | RTT after (ms) | Max/mean load before | Max/mean load after |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| withdraw | 20 | DNS | stable 90 | sin 30 | 0 | 1.3 (1.3 to 1.6) | 1.3 (1.3 to 1.4) | 1.00 | 1.00 |
| withdraw | 20 | Anycast | single_failover 50, stable 40 | fra 35, ist 15 | 10 | 2.4 (2.4 to 2.5) | 169.7 (169.7 to 169.8) | 1.67 | 1.83 (1.83 to 1.83) |
| crash | 20 | DNS | single_failover 30, stable 60 | fra 30 | 6 | 1.3 (1.3 to 1.5) | 169.8 (169.7 to 169.9) | 1.00 | 2.00 |
| crash | 20 | Anycast | stable 40, unavailable 50 | none | 0 | 2.5 (2.4 to 2.5) | none | 1.67 | none |
| crash-monitor | 20 | DNS | single_failover 30, stable 60 | fra 30 | 6 | 1.3 (1.3 to 1.4) | 169.7 (169.7 to 169.8) | 1.00 | 2.00 |
| crash-monitor | 20 | Anycast | single_failover 52, stable 38 | fra 35, ist 17 | 10 (10 to 12) | 2.5 (2.4 to 90.0) | 169.7 (103.1 to 169.7) | 1.67 (1.67 to 2.00) | 1.83 |
| link-down | 20 | DNS | single_failover 30, stable 60 | fra 30 | 6 | 1.4 (1.3 to 1.4) | 169.8 (169.7 to 169.8) | 1.00 | 2.00 |
| link-down | 20 | Anycast | single_failover 50, stable 40 | fra 35, ist 15 | 10 | 2.5 (2.4 to 2.5) | 169.7 (169.7 to 169.7) | 1.67 | 1.83 |
| link-silent | 20 | DNS | single_failover 30, stable 60 | fra 30 | 6 | 1.3 (1.3 to 1.5) | 169.7 (169.7 to 169.8) | 1.00 | 2.00 |
| link-silent | 20 | Anycast | single_failover 50, stable 40 | fra 35, ist 15 | 10 | 2.5 (2.4 to 2.5) | 169.7 (169.7 to 169.7) | 1.67 | 1.83 |
| flap | 20 | DNS | stable 90 | sin 30 | 0 | 1.4 (1.3 to 1.4) | 1.4 (1.3 to 1.4) | 1.00 | 1.00 |
| flap | 20 | Anycast | flapping 50, stable 40 | sin 50 | 80 | 2.5 (2.4 to 2.5) | 2.5 (2.5 to 2.5) | 1.67 | 1.66 (1.66 to 1.67) |
| multipath | 20 | DNS | stable 90 | none | 0 | 1.9 (1.9 to 1.9) | 1.9 (1.9 to 1.9) | 1.00 | 1.00 |
| multipath | 20 | Anycast | flapping 10, stable 80 | none | 138 (134 to 150) | 2.5 (2.4 to 2.5) | 2.5 (2.4 to 2.5) | 1.67 (1.67 to 2.00) | 1.83 (1.81 to 1.84) |

RTT is the median TCP connect time of clients that used the failed site. Classes are defined in FAILOVER.md.

## Flipping

A second view of the same traces, inspired by Zhang et al., *Characterizing Anycast Flipping* (2025). A client is flipping when more than 10% of its connections after the event miss its most used site. Rows are limited to scenarios with at least one such client. The last four columns are medians over flipping clients.

| Scenario | TTL | Mechanism | Flipping client traces | Connection resets | Off main site (%) | Time between flips (s) | RTT gap between its sites (ms) | Flips per minute, whole run |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| flap | 20 | Anycast | 50 of 90 | 153 | 26 (25 to 29) | 5.1 (5.0 to 5.1) | 181.9 (167.2 to 229.7) | 5.3 (4.6 to 5.5) |
| multipath | 20 | Anycast | 10 of 90 | 2 | 47 (41 to 49) | 0.5 (0.4 to 0.6) | 226.8 (226.8 to 226.8) | 79.2 (60.0 to 94.6) |

## Timelines

Each chart shows the first run of a scenario. With more than eight clients, only those that used the failed site or changed site are drawn.

### withdraw, TTL 20

The site stops announcing the anycast prefix. Its server stays up.

![Serving site over time](charts/timeline-withdraw-ttl20.png)

### crash, TTL 20

The edge server is killed. BGP keeps announcing the site.

![Serving site over time](charts/timeline-crash-ttl20.png)

### crash-monitor, TTL 20

The edge server is killed. A local health monitor withdraws the route.

![Serving site over time](charts/timeline-crash-monitor-ttl20.png)

### link-down, TTL 20

Every link of the site goes down, so both ends lose carrier.

![Serving site over time](charts/timeline-link-down-ttl20.png)

### link-silent, TTL 20

Every link of the site drops all packets while it stays up.

![Serving site over time](charts/timeline-link-silent-ttl20.png)

### flap, TTL 20

The site repeatedly withdraws and announces the anycast prefix.

![Serving site over time](charts/timeline-flap-ttl20.png)

### multipath, TTL 20

Nothing fails. Every router starts to balance connections over equally good BGP paths.

![Serving site over time](charts/timeline-multipath-ttl20.png)

## Validity

- Largest delay between a probe's scheduled and actual start: 41.3 ms.
- Failed requests before the failure was injected: 0.
- Times are resolved to one probe round, 0.25 s.
- The failure time is varied within one TTL, so the remaining lifetime of cached DNS answers differs between runs.
- Results describe this emulated topology and its timers, not the public Internet.

Software: kernel 7.0.0-44-generic, python 3.12.3, cpus 12, frr 8.4.4, pdns 4.8.3, unbound 1.19.2, nginx 1.24.0, mininet 2.3.0.
