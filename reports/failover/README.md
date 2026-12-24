# Failover findings

85 live runs in Mininet with FRRouting, PowerDNS, Unbound and NGINX. Every client
requested an object through DNS steering and through anycast four times a second
while one site was broken on purpose. FAILOVER.md describes the method.

| Data | Topology | Clients | Failed site | Runs |
| --- | --- | --- | --- | --- |
| [stack](stack/REPORT.md) | topology.stack.json, synthetic | 3 | dxb | 50 |
| [real](real/REPORT.md) | topology.real.json, from CAIDA relationships | 18 | sin | 35 |

## Recovery time

Median seconds over five runs, with the range in brackets, at a DNS TTL of 20 s.

| Failure | DNS, stack | Anycast, stack | DNS, real | Anycast, real |
| --- | --- | --- | --- | --- |
| Route withdrawn, server healthy | 0 | 0.0 (0.0 to 0.4) | 0 | 0.3 (0.1 to 0.3) |
| Link visibly down | 15.5 (1.8 to 24.6) | 0.3 (0.0 to 0.3) | 13.5 (1.1 to 20.5) | 0.3 (0.1 to 0.3) |
| Server crash with health monitor | 22.3 (8.4 to 24.8) | 2.8 (2.7 to 3.4) | 19.7 (4.6 to 21.3) | 2.8 (2.4 to 3.0) |
| Link silently drops packets | 22.2 (7.9 to 24.6) | 7.9 (6.3 to 8.6) | 18.7 (5.1 to 21.3) | 8.5 (6.8 to 9.0) |
| Server crash | 22.5 (8.1 to 24.3) | never | 12.8 (0.8 to 20.8) | never |

![Recovery on the real topology](real/charts/recovery.png)

1. **Anycast recovers as fast as the failure is detected.** After a withdrawal or a
   visible link failure all routes had changed within 0.5 s. A silent link failure
   waits for the 9 s hold timer, which runs separately for each neighbor, so changes
   were up to 2.1 s apart. A crashed server is never noticed. A simple health monitor
   on the site turns "never" into 2.8 s.
2. **DNS recovery is mostly cache expiry.** The authority changed its answer 0.3 to
   5.7 s after the failure. Clients then waited for the resolver's copy to expire.
   Raising the TTL from 20 to 60 s moved the slowest recovery on the stack topology
   from 24.8 to 50.1 s.
3. **Neither mechanism wins every failure.** Anycast is faster whenever the route
   disappears. DNS is the only one that survives a server crash without a monitor.

## Where clients land

4. **BGP does not choose the nearest site.** On the real topology anycast sent four
   European networks to Singapore at 170 to 230 ms. Losing that site made them
   faster: AS6805 and AS8881 went from 170 to 1.6 ms, AS8717 and AS8866 from 230 to
   35 ms. The six Asian clients went from 1 to 3 ms to between 170 and 231 ms.
5. **DNS moves all clients together, anycast splits them.** DNS sent every affected
   client to Frankfurt. Anycast sent seven to Frankfurt and three to Istanbul, and
   the busiest site carried less of the load (max/mean 1.83 against 2.00).
6. **Ties make the outcome vary.** On the stack topology the same failure sent
   clients to Frankfurt (89 ms) in some runs and to Istanbul (113 ms) in others. On
   the real one, AS9121 and AS12735 started on Singapore instead of Istanbul in 2 of
   35 runs, at 230 ms instead of 3.5 ms.

## Two kinds of flipping

| | Unstable route (flap) | Load balancing (multipath) |
| --- | --- | --- |
| Cause | The site withdraws and announces every 5 s | Routers share traffic over equal BGP paths |
| BGP updates per run | 216 | 0 |
| Clients that flip | all 10 served by the site | 2 of 18, AS9121 and AS12735 |
| Time between flips | 5.1 s | 0.5 s |
| Connection resets, five runs | 153 | 2, both while routes were switching |
| RTT gap between a client's sites | 182 ms (167 to 230) | 227 ms |

Real topology, medians over flipping clients.

![Flipping caused by load balancing](real/charts/timeline-multipath-ttl20.png)

7. **Flipping needs no failure.** With balancing on, two networks sent about half of
   their connections to Istanbul (3.5 ms) and half to Singapore (230 ms). BGP sent
   no update, so monitoring BGP would not show it.
8. **Only the unstable route breaks connections.** Balancing keeps each connection on
   one path. A route change moves connections that are already open, and the new site
   resets them.
9. **It depends on the topology.** On the stack topology one router balanced, but it
   is on no client's anycast path, so no client flipped.

The idea of studying flipping, and the 10% rule used to count flipping clients, come
from Zhang et al., *Characterizing Anycast Flipping: Prevalence and Impact* (2025,
doi 10.1007/978-3-031-85960-1_15). They observe flipping on the Internet, where its
cause is hidden. These runs switch on one cause at a time.

## Limits

- Five failure times were used per TTL, the same ones for every scenario. DNS results
  of different scenarios are therefore related, and medians of five are rough.
- Clients share one resolver, so their DNS recoveries coincide. Real clients use many.
- Several labs ran at once on one laptop. Probes started at most 42 ms late, no
  request failed before an event, and healthy RTT on the stack topology stayed within
  1 ms of the configured 52 ms.
- Link delays, timers and LOCAL_PREF values are configured, so times describe this
  emulation and not the public Internet. Overload was not tested.
