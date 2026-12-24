# Latency-aware anycast local preference

The default policy assigns one `LOCAL_PREF` per relationship role
(`customer 300 > peer 200 > provider 100`). The optional latency policy keeps
those values as fallback and tie-break, but ranks candidate anycast routes for
each router and anycast prefix using measured RTTs.

Set `local_preference_policy.mode` to `latency` in a topology, or use
`topology.preference.json`. Generated FRR configs then use one inbound
route-map per neighbor and anycast prefix, for example:

    route-map IN_PROVIDER_T2EU permit 10
     match ip address prefix-list ANYCAST_ALPHA
     set local-preference 1000000
     set community 65000:3
    route-map IN_PROVIDER_T2EU permit 10000
     set local-preference 100
     set community 65000:3

After BGP convergence, each router pings every site's unicast address (default
five samples, median). Candidate routes are traced from the live BGP table to
their origin site. Sites are grouped by median RTT within `tolerance_ms`;
relationship preference breaks ties. Unreachable sites rank last. The controller
applies the resulting per-neighbor values through `vtysh`, soft-refreshes inbound
routes, and repeats until the plan is stable. Non-anycast routes and outbound
export policy are unchanged.

Run the comparison on Linux as root:

    sudo /usr/bin/python3 preference_experiment.py --config topology.preference.json
    sudo /usr/bin/python3 lab.py --config topology.preference.json --check

`topology.preference.json` adds three multihomed clients. `ispmh` and `ispmh2`
buy transit from `t2eu` (fast path to `fra`) while peering with `t2tr` (slower
path to `ist`, 15 ms and 30 ms links). `ispmh3` buys transit from `t2gulf`
(fast path to `dxb`) while peering with `t2tr` (35 ms link). Relationship policy
prefers the peer route to `ist` for all three; latency policy switches them to
`fra`, `fra`, and `dxb`. On the default topology every client is already at its
lowest-RTT site.

Inspect `preference.json` in the printed runtime directory for before/after
client metrics, and `local-preference.json` for measured RTT samples, per-router
candidate ranks, assigned values, and applied change rounds.

Offline tests:

    python3 -m unittest test_preference

The controller measures locally from each router and changes lab-wide local
preferences; it is not AnyOpt's announcement-subset optimization. A router with
only one reachable anycast route cannot change catchments through local
preference.

Related papers and phase report:

- **AnyOpt** — Zhang et al., ACM SIGCOMM 2021, DOI `10.1145/3452296.3472935`
  (primary reference for anycast catchments and provider site selection).
- **BAUP** — Wei et al., TMA 2020,
  [Bidirectional Anycast/Unicast Probing](https://dl.ifip.org/db/conf/tma/tma2020/tma2020-camera-paper08.pdf)
  (next paper: anycast vs unicast latency probing and routing diagnosis).
- Full phase report: `reports/local-pref/REPORT.md`; visual guide:
  `local_pref_guide.gif` / `local_pref_guide.html`.
