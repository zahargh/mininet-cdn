# Mininet CDN lab

The network in `topology.stack.json` has 14 nodes, 13 links and 12 distinct ASes. FRRouting exchanges routes. Unbound on `pubdns` resolves queries through PowerDNS on `t2eu` for Alpha’s zone, `alpha.test`. NGINX runs the dedicated origin on `origina` and the three edge caches on `fra`, `ist` and `dxb`.

## Run

From the extracted directory, on a Linux VM with the packages listed in TESTING.md:

```bash
sudo /usr/bin/python3 lab.py               # interactive Mininet prompt
sudo /usr/bin/python3 lab.py --check       # live DNS, delivery, cache and catchment checks
sudo /usr/bin/python3 lab.py --no-ecs --check
sudo ./run_demo.sh                      # all nine checkpoints on one live network
sudo /usr/bin/python3 demo.py --task resolver
sudo /usr/bin/python3 preference_experiment.py --config topology.preference.json
```

The individual demo tasks are environment, topology, bgp, dataset, anycast, dns, resolver, measurements, and integrated. Dataset replay uses the current lab's FRR paths. Measurements ping each provider's site-specific addresses five times per client and compare the selected site's median with the minimum. The integrated task checks healthy DNS, HTTP, caching and anycast. The bundled configuration has no withdrawal scenario. A fresh invocation rebuilds the lab.

## Read the code

1. `topology.stack.json` sets the graph, link parameters, service placement, DNS policy and expected anycast catchments.
2. `lab.py` parses arguments, loads `model.py`, builds the namespaces and waits for routes.
3. `cdn_stack.py` configures and launches the four NGINX servers, PowerDNS and Unbound.
4. `stack_checks.py` checks DNS and HTTP delivery, cache misses and hits, and actual anycast catchments. `node_command.py` runs commands in the nodes.
5. `demo.py` presents the live evidence. `bgp_dataset.py` replays route records; `measurement.py` and `measure.py` analyze RTT samples.
6. `preference.py` and `preference_experiment.py` implement and compare latency-aware anycast local preference; see PREFERENCE.md.

For induced failovers, recovery timing and the failover report see FAILOVER.md. Results are in reports/failover.

For generation, the unit suite, native config validation, and packet-level inspection see TESTING.md. PROJECT_PROPOSAL.md describes the research goals.
