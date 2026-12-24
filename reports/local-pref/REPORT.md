# Phase report — latency-aware anycast local preference and site selection

**Owner:** Amirmohammad Gomar

**Task from TA meeting:** “details instead of abstraction, local preference logic
with ping or another method.”

## Papers

### AnyOpt: Predicting and Optimizing IP Anycast Performance

Xiao Zhang, Tanmoy Sen, Zheyuan Zhang, Tim April, Balakrishnan Chandrasekaran,
David Choffnes, Bruce M. Maggs, Haiying Shen, Ramesh K. Sitaraman, Xiaowei Yang.
ACM SIGCOMM 2021. DOI: 10.1145/3452296.3472935.
[PDF](https://users.cs.duke.edu/~bmm/assets/pubs/ZhangSZACCMSSY21.pdf)

Used as the main reference for provider-controlled anycast catchments:
pairwise site preferences, total orders, announcement subsets, and why
`LOCAL_PREF` differences across ASes can produce non-transitive preferences.
Our site selection implements the provider-side subset concept in a simplified
lab form; it is not a full AnyOpt implementation (no pairwise announcement-order
discovery, two-level predictor, or SPLPO optimizer).

### Next paper: Bidirectional Anycast/Unicast Probing (BAUP): Optimizing CDN Anycast

Lan Wei, Marcel Flores, Harkeerat Bedi, John Heidemann. TMA 2020.
[PDF](https://dl.ifip.org/db/conf/tma/tma2020/tma2020-camera-paper08.pdf)

Complements AnyOpt with a simpler measurement method: compare anycast latency
with unicast latency to the same CDN site, then use forward/reverse traceroutes
to localize routing detours and evaluate peering/policy changes. This matches
our use of site unicast RTT versus anycast serving-site measurements and the
real-world boundary between what the provider controls and what remote ASes
choose through their own BGP policies.

## What was implemented

Everything is additive to the existing phase-one lab and ECS/cache experiments.

1. **Baseline (`relationship` policy)** — static FRR inbound route-maps with
   `customer 300 > peer 200 > provider 100`; all sites announce anycast.
2. **Oracle latency local preference (`preference.py`)** — lab-wide latency
   ranking of received routes; modifies every router. Kept as an infeasible
   upper bound, not a deployable claim.
3. **Realistic autonomous local preference (`realistic_preference.py`)**:
   - only configured agent ASes change their own router;
   - own router pings site unicast addresses (median of repeated samples);
   - only routes actually present in the router’s BGP RIB are candidates;
   - same-class reorder needs ≥ `min_gain_ms` (5 ms), cross-class needs
     ≥ `cross_tier_gain_ms` (15 ms), and `protected_roles` (`customer`) cannot
     be cross-tier demoted;
   - winner ordering is written to per-neighbor route-map entries matching the
     anycast prefix, refreshed with `clear bgp … soft in`;
   - partial adoption is explicit: `ispmh3` is not an agent.
4. **Site selection (`site_selection.py`)** — provider-only control:
   - provider measures site-to-client RTTs from its own sites;
   - evaluates non-empty site announcement subsets, leaving transit/client
     `LOCAL_PREF` untouched;
   - exhaustive selection for 3 sites, greedy removal for the 6-site fixture;
   - honest trade-off: withdrawing sites helps aggregate RTT but hurts clients
     whose nearest site was removed.
5. **Fixtures and comparison**:
   - `topology.preference.json` — 3-site, 6-client rate/local-pref fixture;
   - `topology.compare.json` — 3-site, 8-client fixture with same-tier and
     cross-tier cases plus a site-selection trade-off client;
   - `topology.scale.json` — 27 routers, 31 links, 22 ASes, 6 sites and
     12 clients;
   - `compare_methods.py` — baseline, oracle-latency, realistic-local-pref and
     site-selection in one lab with a shared candidate RTT matrix so unchanged
     paths compare without run-to-run ping noise.
6. **Visual guide**: `local_pref_guide.gif`, `local_pref_guide.html` and
   `LOCAL_PREF_GUIDE.md` show one measured decision (`ispmh`) step by step.

## Commands

```bash
sudo /usr/bin/python3 preference_experiment.py --config topology.preference.json
sudo /usr/bin/python3 compare_methods.py --config topology.compare.json
sudo /usr/bin/python3 compare_methods.py --config topology.scale.json --output /tmp/scale-comparison.json
sudo /usr/bin/python3 lab.py --config topology.preference.json --check
```

Offline tests:

```bash
python3 -m unittest discover -v
```

## Results

### 3-site comparison (`topology.compare.json`)

| Metric | Baseline | Oracle (infeasible) | Realistic local-pref | Site selection |
|---|---:|---:|---:|---:|
| Mean absolute inflation | 24.56 ms | 0.00 ms | 8.89 ms | 5.84 ms |
| Mean relative inflation | 2.82× | 1.00× | 1.74× | 1.49× |
| Suboptimal fraction | 50.0% | 0% | 12.5% | 12.5% |
| Mean selected RTT | 53.01 ms | 28.45 ms | 37.34 ms | 34.29 ms |

Realistic local-pref fixes `ispmh`, `ispmh2` and `ispeq`; `ispmh3` remains a
non-agent. Site selection chooses `dxb + fra`, leaving `isplocal` on slower
`fra`.

### Scaled comparison (`topology.scale.json`)

27 routers, 31 links, 22 ASes, 6 sites (`fra`, `ist`, `dxb`, `lon`, `sin`,
`teh`) and 12 clients.

| Metric | Baseline | Oracle (infeasible) | Realistic local-pref | Site selection (greedy) |
|---|---:|---:|---:|---:|
| Mean absolute inflation | 18.98 ms | 0.00 ms | 5.60 ms | 4.88 ms |
| Mean relative inflation | 2.68× | 1.00× | 1.54× | 1.48× |
| Suboptimal fraction | 41.7% | 0% | 8.3% | 25.0% |
| Mean selected RTT | 30.22 ms | 11.24 ms | 16.84 ms | 16.12 ms |
| Suboptimal clients | 5/12 | 0/12 | 1/12 | 3/12 |

Realistic local-pref changes `ispmh`, `ispmh2`, `ispeq`, `ispuk`; residual
suboptimal is only non-adopter `ispmh3`. Site selection greedy evaluates
16 subsets and selects `dxb + fra + sin + teh` (removes `ist` and `lon`),
leaving three clients with residual inflation.

### Verification

- Offline suite: 62/62 tests pass.
- Live comparison completed in a privileged Ubuntu 24.04 Docker container with
  Mininet/FRR/PowerDNS/Unbound/NGINX; no leaked processes.
- Default `topology.stack.json --check` and `--no-ecs --check` still pass;
  existing ECS/cache paths were not changed.
- Evidence files: `preference.json`, `local-preference.json`,
  `realistic-local-preference.json`, `site-selection.json` in runtime dirs.

## Feasibility and limitations

- Real BGP `LOCAL_PREF` is AS-local and non-transitive; realistic local-pref
  is feasible only as an opt-in policy deployed by each participating AS on its
  own router. It is not a CDN-wide global control.
- Our lab gives each agent AS one router; a real multi-router AS needs the same
  policy deployed on border routers or iBGP/route-reflector propagation to make
  the decision AS-wide.
- Site selection uses only provider-owned announcements, which is feasible, but
  live subset enumeration is a lab stand-in for offline AnyOpt prediction;
  greedy removal is a heuristic and excludes load, capacity and redundancy
  constraints.
- Both methods use one-shot measurements, configured site-unicast inventory,
  static Mininet links and active probing; real deployments need periodic
  probing, hysteresis, damping and target discovery.
- The oracle result (zero inflation everywhere) is an upper bound and is not
  presented as a deployable solution.

## Next reading focus (BAUP)

1. How anycast vs unicast latency comparison identifies detours and congestion.
2. How forward/reverse traceroutes localize the cause and handle asymmetry.
3. Which fixes are provider-controlled (peering/policy/announcements) versus
   remote-AS-controlled.
4. How BAUP’s measurement approach could replace our simple site-unicast probes
   or site-selection score in a future phase.
