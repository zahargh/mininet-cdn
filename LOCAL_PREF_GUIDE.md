# Realistic local-preference visual guide

Visual walkthrough: [local_pref_guide.gif](local_pref_guide.gif) (7 slides) or
interactive [local_pref_guide.html](local_pref_guide.html) (arrow keys to step).

Example uses the scaled fixture decision for agent AS `ispmh` (AS 64526).

## 1. Who acts

Only ASes listed in `realistic_preference.agents` modify their own router's
inbound route-maps for the anycast prefix. Transit routers and non-agent ASes
(such as `ispmh3`) are never changed. The policy parameters are:

- `min_gain_ms` = 5 ms for routes in the same relationship class;
- `cross_tier_gain_ms` = 15 ms to promote a lower relationship tier;
- `protected_roles` = `["customer"]` — customer routes are not demoted for latency.

## 2. Measure elapsed network RTT

Each agent pings each site's unicast address from its own router loopback
(7 pings, 0.05 s apart; median of valid replies). For `ispmh`:

| Site | Measured RTT | Candidate route in its RIB? |
|---|---:|---|
| `fra` | 10.4 ms | yes, via provider `t2eu` |
| `ist` | 38.0 ms | yes, via peer `t2tr` |
| `dxb` | 95.9 ms | no |
| `lon` | 18.2 ms | no |
| `sin` | 73.2 ms | no |
| `teh` | 97.8 ms | no |

Only sites reachable through routes actually received in this router's BGP table
are candidates; the agent never uses hidden routes or global knowledge.

## 3. Read the router's own BGP RIB

`ispmh` has two candidate routes for `203.0.113.1/32`:

| Neighbor | Relationship | Origin site | RTT | Base LOCAL_PREF |
|---|---|---|---:|---:|
| `t2eu` | provider | `fra` | 10.4 ms | 100 |
| `t2tr` | peer | `ist` | 38.0 ms | 200 |

Baseline BGP picks `t2tr → ist` because `LOCAL_PREF` is compared first
(200 > 100), even though `fra` is much faster.

## 4. Calculate gain and check thresholds

For each alternative received route:

```
gain = baseline_rtt - candidate_rtt
```

For `fra`:

```
gain = 38.0 - 10.4 = 27.6 ms
```

- The role changes from peer (baseline) to provider (candidate), so
  `cross_tier_gain_ms` = 15 ms applies.
- Baseline role `peer` is not protected.
- 27.6 ms ≥ 15 ms → eligible. The lowest-RTT eligible route wins: `t2eu → fra`.

Same-class example (`ispeq`): both routes are provider class; gain 35.0 ms ≥
5 ms → switches to `resell → fra`. Timeout/unreachable routes are skipped; a
dead baseline route can fail over to a live candidate.

## 5. Assign concrete LOCAL_PREF values

Final order is winner first, then remaining routes ordered by relationship
preference and RTT. Values descend by 1,000,000 per position:

```
1. t2eu → fra = 2,000,000
2. t2tr → ist = 1,000,000
```

Only the anycast prefix-list match gets these values; all other prefixes fall
through to sequence 10000 and keep normal `customer > peer > provider` local
preference.

```
route-map IN_PROVIDER_T2EU permit 10
 match ip address prefix-list ANYCAST_ALPHA
 set local-preference 2000000
 set community 65000:3
!
route-map IN_PEER_T2TR permit 10
 match ip address prefix-list ANYCAST_ALPHA
 set local-preference 1000000
 set community 65000:2
!
route-map IN_PROVIDER_T2EU permit 10000
 set local-preference 100
 set community 65000:3
```

## 6. Apply and let BGP select the path

The controller installs route-maps via `vtysh`, runs
`clear bgp ipv4 unicast * soft in`, waits for routes to stabilize, and repeats
until the plan is unchanged.

BGP then compares candidate paths at `ispmh`:

1. **LOCAL_PREF** (first): `2,000,000` for `t2eu` vs `1,000,000` for `t2tr`.
   The comparison stops there; `t2eu → fra` wins.
2. Only on equal LOCAL_PREF would BGP continue with AS-path length, origin,
   MED, eBGP/iBGP, IGP metric, router ID, older-path tie-break, neighbor IP.

Anycast traffic now goes to `fra` (10.4 ms instead of 38.0 ms; inflation 27.6
→ 0 ms). Other routers are unaffected.

## 7. Realistic result and limits

- `ispmh` improves from `ist` 38.0 ms to `fra` 10.4 ms.
- `ispmh3` is not an agent and stays on `ist` (77.5 ms) — residual suboptimal
  1/12 clients in the scaled fixture.
- The policy is feasible as an **AS-local opt-in mechanism**: an AS that owns
  its router can run probes and set its own inbound local-preference.
- Real-world caveats: RTT to unicast may differ from the anycast data path;
  probes are noisy and need hysteresis; an AS needs multiple received routes;
  and a CDN cannot force client or transit ASes to deploy it.
