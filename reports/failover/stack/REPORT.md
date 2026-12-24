# Failover report

50 live runs on `topology.stack.json` with 3 clients and sites dxb, fra, ist. Each client sent one DNS-steered and one anycast request every 0.25 s with a 1.0 s limit. Values are the median over runs, with the range in brackets. Times are seconds after the failure.

## Recovery

Recovery is the start of the first three consecutive rounds in which at least 95% of clients receive a valid object, counted after service first drops. Zero means service never dropped. Outage adds up the time below that level. A flap injects several failures and multipath none, so they have no single recovery time.

![Recovery time for each scenario](charts/recovery.png)

| Scenario | TTL | Runs | Failed site | DNS recovery (s) | Anycast recovery (s) | DNS outage (s) | Anycast outage (s) | DNS failed requests | Anycast failed requests |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| withdraw | 20 | 5 | dxb | 0.0 | 0.0 (0.0 to 0.4) | 0.0 | 0.0 (0.0 to 0.2) | 0.0% | 0.0 (0.0 to 0.5)% |
| crash | 20 | 5 | dxb | 22.5 (8.1 to 24.3) | not recovered | 22.5 (8.1 to 24.2) | not recovered | 42.9 (15.6 to 45.9)% | 66.7 (66.2 to 66.7)% |
| crash-monitor | 20 | 5 | dxb | 22.3 (8.4 to 24.8) | 2.8 (2.7 to 3.4) | 22.2 (8.4 to 24.8) | 2.8 (2.7 to 3.2) | 42.4 (16.1 to 46.8)% | 5.2 (5.2 to 6.2)% |
| link-down | 20 | 5 | dxb | 15.5 (1.8 to 24.6) | 0.3 (0.0 to 0.3) | 15.5 (1.8 to 24.5) | 0.2 (0.0 to 0.2) | 29.5 (3.3 to 46.3)% | 0.5 (0.0 to 0.5)% |
| link-silent | 20 | 5 | dxb | 22.2 (7.9 to 24.6) | 7.9 (6.3 to 8.6) | 22.2 (7.9 to 24.5) | 7.8 (6.2 to 8.5) | 42.1 (15.1 to 46.3)% | 14.7 (11.9 to 16.1)% |
| flap | 20 | 5 | dxb | - | - | 0.0 | 0.8 (0.5 to 1.0) | 0.0% | 0.7 (0.4 to 0.9)% |
| multipath | 20 | 5 | none | - | - | 0.0 | 0.0 | 0.0% | 0.0% |
| crash | 60 | 5 | dxb | 32.3 (9.6 to 50.1) | not recovered | 32.3 (9.6 to 50.1) | not recovered | 28.8 (8.6 to 44.5)% | 66.5 (66.5 to 66.7)% |
| link-down | 60 | 5 | dxb | 31.8 (9.4 to 49.9) | 0.2 (0.0 to 0.3) | 31.8 (9.4 to 49.9) | 0.2 (0.0 to 0.2) | 28.3 (8.4 to 44.3)% | 0.2 (0.0 to 0.2)% |
| link-silent | 60 | 5 | dxb | 32.1 (9.6 to 49.9) | 7.6 (6.3 to 9.2) | 32.1 (9.6 to 49.9) | 7.5 (6.2 to 9.2) | 28.6 (8.6 to 44.3)% | 6.6 (5.5 to 8.2)% |

The failed share depends on how long each run was observed, so compare it only between rows with the same TTL.

### Causes of failed requests

| Scenario | TTL | Mechanism | Requests by cause, all runs |
| --- | --- | --- | --- |
| withdraw | 20 | Anycast | connection reset 2 |
| crash | 20 | DNS | connection refused 740, connection reset 2 |
| crash | 20 | Anycast | connection refused 1402 |
| crash-monitor | 20 | DNS | connection refused 742, connection reset 2 |
| crash-monitor | 20 | Anycast | connection refused 112, network unreachable 4 |
| link-down | 20 | DNS | network unreachable 572, no response 2 |
| link-down | 20 | Anycast | no response 4, network unreachable 4 |
| link-silent | 20 | DNS | network unreachable 444, no response 296 |
| link-silent | 20 | Anycast | no response 300 |
| flap | 20 | Anycast | connection reset 22, network unreachable 8 |
| crash | 60 | DNS | connection refused 1296, connection reset 4 |
| crash | 60 | Anycast | connection refused 3000, connection reset 4 |
| link-down | 60 | DNS | network unreachable 1280, no response 10 |
| link-down | 60 | Anycast | connection reset 4, no response 2 |
| link-silent | 60 | DNS | network unreachable 990, no response 304 |
| link-silent | 60 | Anycast | no response 300, network unreachable 2 |

## Control plane

| Scenario | TTL | Monitor detects | Route withdrawn | Authority changes answer | First route change | Last route change | Routers that changed | BGP updates received |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| withdraw | 20 | none | 0.0 | none | 0.2 (0.1 to 0.2) | 0.3 (0.3 to 0.3) | t1asia, t2gulf | 9 |
| crash | 20 | none | none | 2.6 (1.9 to 4.4) | none | none | none | 0 |
| crash-monitor | 20 | 2.4 (2.4 to 3.0) | 2.4 (2.4 to 3.0) | 3.3 (1.9 to 5.2) | 2.6 (2.5 to 3.2) | 2.7 (2.7 to 3.3) | t1asia, t2gulf | 9 |
| link-down | 20 | none | none | 1.9 (0.4 to 3.7) | 0.1 (0.1 to 0.1) | 0.2 (0.2 to 0.2) | t1asia, t2gulf | 17 |
| link-silent | 20 | none | none | 4.0 (2.4 to 5.6) | 7.8 (6.1 to 8.5) | 7.9 (6.2 to 8.6) | t1asia, t2gulf | 17 |
| flap | 20 | none | 0.0 | none | 0.2 (0.1 to 0.2) | 35.7 (35.4 to 35.7) | t1asia, t2gulf | 68 |
| multipath | 20 | none | none | none | 0.1 (0.1 to 0.1) | 0.1 (0.1 to 0.1) | t1eu | 0 |
| crash | 60 | none | none | 4.1 (2.3 to 5.2) | none | none | none | 0 |
| link-down | 60 | none | none | 2.6 (0.4 to 4.8) | 0.1 (0.1 to 0.1) | 0.2 (0.2 to 0.2) | t1asia, t2gulf | 17 |
| link-silent | 60 | none | none | 3.8 (1.2 to 5.0) | 7.5 (6.1 to 8.9) | 7.7 (6.3 to 9.1) | t1asia, t2gulf | 17 |

## Client behavior

| Scenario | TTL | Mechanism | Client traces by class | Final site of affected clients | Mapping changes | RTT before (ms) | RTT after (ms) | Max/mean load before | Max/mean load after |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| withdraw | 20 | DNS | stable 15 | dxb 10 | 0 | 52.6 (52.3 to 52.8) | 52.5 (52.2 to 52.6) | 2.00 | 2.00 |
| withdraw | 20 | Anycast | single_failover 10, stable 5 | fra 8, ist 2 | 2 | 52.6 (52.4 to 52.7) | 88.7 (88.3 to 112.6) | 2.00 | 2.99 (1.99 to 3.00) |
| crash | 20 | DNS | single_failover 10, stable 5 | fra 10 | 2 | 52.6 (52.3 to 52.7) | 88.7 (88.3 to 88.7) | 2.00 | 3.00 |
| crash | 20 | Anycast | stable 5, unavailable 10 | none | 0 | 52.4 (52.3 to 52.6) | none | 2.00 | none |
| crash-monitor | 20 | DNS | single_failover 10, stable 5 | fra 10 | 2 | 52.4 (52.2 to 52.6) | 88.5 (88.3 to 88.7) | 2.00 | 3.00 |
| crash-monitor | 20 | Anycast | single_failover 10, stable 5 | fra 6, ist 4 | 2 | 52.5 (52.2 to 52.8) | 88.8 (88.4 to 112.6) | 2.00 | 3.00 (2.00 to 3.00) |
| link-down | 20 | DNS | single_failover 10, stable 5 | fra 10 | 2 | 52.4 (52.2 to 52.6) | 88.5 (88.3 to 88.6) | 2.00 | 3.00 |
| link-down | 20 | Anycast | single_failover 10, stable 5 | fra 6, ist 4 | 2 | 52.3 (52.3 to 52.7) | 88.7 (88.4 to 112.6) | 2.00 | 2.99 (2.00 to 3.00) |
| link-silent | 20 | DNS | single_failover 10, stable 5 | fra 10 | 2 | 52.3 (52.3 to 52.7) | 88.4 (88.2 to 88.5) | 2.00 | 3.00 |
| link-silent | 20 | Anycast | single_failover 10, stable 5 | fra 6, ist 4 | 2 | 52.5 (52.3 to 52.6) | 88.9 (88.3 to 112.7) | 2.00 | 3.00 (2.00 to 3.00) |
| flap | 20 | DNS | stable 15 | dxb 10 | 0 | 52.4 (52.3 to 52.7) | 52.4 (52.3 to 52.5) | 2.00 | 2.00 |
| flap | 20 | Anycast | flapping 10, stable 5 | dxb 10 | 16 | 52.4 (52.3 to 52.6) | 52.5 (52.3 to 52.6) | 2.00 | 1.80 (1.78 to 2.00) |
| multipath | 20 | DNS | stable 15 | none | 0 | 52.1 (52.1 to 52.2) | 52.1 (52.1 to 52.2) | 2.00 | 2.00 |
| multipath | 20 | Anycast | stable 15 | none | 0 | 52.2 (52.2 to 52.2) | 52.2 (52.2 to 52.2) | 2.00 | 2.00 |
| crash | 60 | DNS | single_failover 10, stable 5 | fra 10 | 2 | 52.4 (52.3 to 52.5) | 88.5 (88.3 to 88.6) | 2.00 | 3.00 |
| crash | 60 | Anycast | stable 5, unavailable 10 | none | 0 | 52.3 (52.3 to 52.6) | none | 2.00 | none |
| link-down | 60 | DNS | single_failover 10, stable 5 | fra 10 | 2 | 52.4 (52.3 to 52.4) | 88.3 (88.3 to 88.4) | 2.00 | 3.00 |
| link-down | 60 | Anycast | single_failover 10, stable 5 | fra 8, ist 2 | 2 | 52.4 (52.2 to 52.5) | 88.6 (88.3 to 112.3) | 2.00 | 2.99 (2.00 to 3.00) |
| link-silent | 60 | DNS | single_failover 10, stable 5 | fra 10 | 2 | 52.4 (52.3 to 52.6) | 88.4 (88.2 to 88.5) | 2.00 | 3.00 |
| link-silent | 60 | Anycast | single_failover 10, stable 5 | fra 10 | 2 | 52.4 (52.3 to 52.5) | 88.4 (88.4 to 88.5) | 2.00 | 3.00 |

RTT is the median TCP connect time of clients that used the failed site. Classes are defined in FAILOVER.md.

## Flipping

A second view of the same traces, inspired by Zhang et al., *Characterizing Anycast Flipping* (2025). A client is flipping when more than 10% of its connections after the event miss its most used site. Rows are limited to scenarios with at least one such client. The last four columns are medians over flipping clients.

| Scenario | TTL | Mechanism | Flipping client traces | Connection resets | Off main site (%) | Time between flips (s) | RTT gap between its sites (ms) | Flips per minute, whole run |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| flap | 20 | Anycast | 10 of 15 | 22 | 27 (26 to 27) | 5.1 (5.0 to 5.1) | 36.1 (36.0 to 36.1) | 5.3 (4.6 to 5.5) |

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

### crash, TTL 60

The edge server is killed. BGP keeps announcing the site.

![Serving site over time](charts/timeline-crash-ttl60.png)

### link-down, TTL 60

Every link of the site goes down, so both ends lose carrier.

![Serving site over time](charts/timeline-link-down-ttl60.png)

### link-silent, TTL 60

Every link of the site drops all packets while it stays up.

![Serving site over time](charts/timeline-link-silent-ttl60.png)

## Validity

- Largest delay between a probe's scheduled and actual start: 28.3 ms.
- Failed requests before the failure was injected: 0.
- Times are resolved to one probe round, 0.25 s.
- The failure time is varied within one TTL, so the remaining lifetime of cached DNS answers differs between runs.
- Results describe this emulated topology and its timers, not the public Internet.

Software: kernel 7.0.0-44-generic, python 3.12.3, cpus 12, frr 8.4.4, pdns 4.8.3, unbound 1.19.2, nginx 1.24.0, mininet 2.3.0.
