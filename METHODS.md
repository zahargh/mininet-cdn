# Comparing anycast preference methods

`topology.compare.json` adds two scenarios for comparing local-preference and
site-selection approaches without changing the existing fixtures:

- `ispeq` is a multihomed client buying transit from `t2eu` (via reseller
  `resell`, fast path to `fra`) and `t2tr` (short AS path to `ist`, 20 ms
  access link). Both routes are provider routes, so relationship `LOCAL_PREF`
  is tied; baseline BGP prefers the shorter path to `ist`.
- `isplocal` is attached to `t2tr` (2 ms link); its fastest site is `ist`.
  This creates a real trade-off when `ist` announcements are withdrawn.

## Commands

Run on the Linux root Mininet VM:

    sudo /usr/bin/python3 compare_methods.py --config topology.compare.json
    sudo /usr/bin/python3 compare_methods.py --config topology.scale.json --output /tmp/scale-comparison.json

All four methods run sequentially in one lab. The client-to-site candidate RTT
matrix is measured once and reused, and route-maps or announcements are restored
between methods, so unchanged paths have identical numbers rather than
run-to-run ping jitter. `compare_methods.py` prints per-client and aggregate
metrics for all four methods. Runtime evidence files are written by the
individual runs:

- `local-preference.json` for `oracle-latency`
- `realistic-local-preference.json` for `realistic-local-pref`
- `site-selection.json` for `site-selection`

Offline tests:

    python3 -m unittest test_realistic_preference test_site_selection

## Methods

1. **`baseline`** — static relationship policy (`customer 300 > peer 200 >
   provider 100`), all three sites announce anycast.
2. **`oracle-latency`** — existing lab-wide latency-aware local preference
   (`preference.py`). Every router measures router-to-site RTT and overrides
   its anycast preference. This is an infeasible central/oracle upper bound
   because independent transit and client ASes would not let one operator set
   their local preferences.
3. **`realistic-local-pref`** — autonomous per-AS local preference:
   - only ASes listed in `realistic_preference.agents` change their own
     router's `LOCAL_PREF`; `ispmh`, `ispmh2`, and `ispeq` deploy it while
     `ispmh3` deliberately keeps baseline policy (partial adoption);
   - each agent measures its own router-to-site RTT and traces only routes it
     actually receives;
   - within the same relationship class, latency reorders when the gain is at
     least `min_gain_ms` (5 ms);
   - across relationship classes, a lower tier can beat a higher tier only
     when the gain is at least `cross_tier_gain_ms` (15 ms), and protected
     roles (`customer` by default) are never demoted for latency;
   - unreachable routes lose to live ones.
4. **`site-selection`** — provider-controlled only:
   - the provider measures site-to-client RTTs from its own edge sites;
   - it tries non-empty subsets of site anycast announcements using only the
     site routers' own `network`/`no network` commands;
   - no transit or client `LOCAL_PREF` is touched;
   - it picks the subset with the lowest measured mean client RTT. With
     `isplocal` best served by `ist`, withdrawing `ist` improves mean RTT but
     leaves residual inflation for `isplocal` — a real-world trade-off.

## Scaled fixture

`topology.scale.json` expands the comparison to 27 routers, 31 links, 22 ASes,
6 sites (`fra`, `ist`, `dxb`, `lon`, `sin`, `teh`) and 12 clients, adding
regions and client access patterns. It uses 7 ping samples at 0.05 s intervals
and selects sites with a **greedy removal** algorithm (evaluate removing each
currently enabled site, keep the best improvement, repeat) because exhaustive
enumeration grows as 2^sites. The 3-site fixture keeps exhaustive selection.

## Related papers

- **AnyOpt** — Zhang et al., ACM SIGCOMM 2021, DOI
  `10.1145/3452296.3472935`: provider-controlled anycast catchment prediction
  and site-subset optimization. Our site selection is a simplified,
  lab-scale version of the provider subset control, not a full AnyOpt
  implementation (no pairwise announcement-order discovery or SPLPO optimizer).
- **BAUP** — Wei et al., TMA 2020:
  [Bidirectional Anycast/Unicast Probing](https://dl.ifip.org/db/conf/tma/tma2020/tma2020-camera-paper08.pdf).
  Compares anycast and unicast latency and localizes routing detours with
  traceroutes; the next paper to read for Amir.
- Phase report: [reports/local-pref/REPORT.md](reports/local-pref/REPORT.md).

## Notes on feasibility

- Real BGP `LOCAL_PREF` is local and non-transitive; the autonomous method is
  feasible for an AS that controls its own router and equal-tier routes.
- A CDN cannot set client/transit local preferences; site selection is the
  achievable provider-side lever. It is not expected to make inflation zero:
  shared prefixes, conflicting clients, and omitted sites leave residual
  inflation.
- Measurement and announcement changes in this lab are fast because Mininet
  links are controlled; real deployments would add probe noise, hysteresis,
  and BGP convergence/route-flap limits.
