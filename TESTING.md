# Verify the CDN lab

## 1. Run unit tests and generate configs

Use Python 3.10 or later in the extracted directory.

```bash
python3 -m unittest discover -v
build=$(mktemp -d)
python3 lab.py --generate "$build/ecs"
python3 lab.py --no-ecs --generate "$build/plain"
```

Both runs generate the same topology. ECS changes the resolver configuration.
`lab.py --config topology.preference.json --generate "$build/preference"` adds per-neighbor anycast route-maps for the latency local-preference policy (see PREFERENCE.md).

## 2. Check the native software and generated configurations

Use a dedicated Linux VM with root access, network namespaces and traffic control. A Debian 13 package starting point is below. Use the distribution Python that can import Mininet. The lab starts its own service instances in router namespaces.

```bash
sudo apt install mininet frr pdns-server pdns-backend-bind unbound nginx dnsutils curl iproute2 iputils-ping procps
/usr/bin/python3 -c 'from mininet.net import Mininet'
pdns_server --version
unbound -V
nginx -v
/usr/lib/frr/bgpd --version
```

Check that Unbound lists the subnetcache module. With the build directory from step 1, check both resolver modes, PowerDNS settings, zone loading and the origin and three edge NGINX configurations. PowerDNS 4.x uses the command below for zones. On PowerDNS 5.x use `zone check alpha.test` in place of `check-zone alpha.test`.

```bash
unbound-checkconf "$build/ecs/pubdns/unbound.conf"
unbound-checkconf "$build/plain/pubdns/unbound.conf"
pdns_server --config-dir="$build/ecs/t2eu" --config=check
pdnsutil --config-dir="$build/ecs/t2eu" check-zone alpha.test
for node in fra ist dxb origina; do
    sudo nginx -t -p "$build/ecs/$node/" -c "$build/ecs/$node/nginx.conf" || exit 1
done
```

Require a successful check for every service and zone. Runtime DNS queries in step 3 also exercise the Lua policy and its asynchronous TCP health checks.

## 3. Exercise the stack with ECS on and off

```bash
sudo /usr/bin/python3 lab.py --config topology.stack.json --check
sudo /usr/bin/python3 lab.py --config topology.stack.json --no-ecs --check
```

Each invocation creates a fresh network and cache. Require exit status zero and **PASS: live CDN checks** from both runs. The checker saves the healthy baseline in `catchments.json` in the printed runtime directory. Expected entries follow.

| Client | Healthy DNS site in either ECS mode | Expected anycast site |
| --- | --- | --- |
| ispeu | fra | fra |
| ispir1 | fra | dxb |
| ispir2 | fra | dxb |

PowerDNS uses the healthy default `fra` for `cdn.alpha.test` because Alpha's `mappings` is empty. The anycast name `any.alpha.test` resolves to `203.0.113.1`; each client's installed route determines the edge.

The checker verifies UDP and TCP lookups through Unbound, fetches the same fresh object twice, requires MISS then HIT, checks the provider, site and body, and counts one matching GET in `origina/access.log`. It also fetches the object over anycast and compares the HTTP site ID with the configured catchment. This topology omits the optional withdrawal scenario, which requires an independent control provider.

## 4. Inspect TTL, ECS and BGP independently

Start an interactive run from the Linux shell.

```bash
sudo /usr/bin/python3 lab.py
```

At the Mininet prompt, wait for the Frankfurt DNS answer, then compare the remaining TTL over successive queries. The configured TTL is eight seconds. Source probes from each client's advertised loopback.

```text
ispir1 dig -b 10.255.0.12 @10.255.0.8 cdn.alpha.test A +noall +answer
ispir1 sleep 2
ispir1 dig -b 10.255.0.12 @10.255.0.8 cdn.alpha.test A +noall +answer
ispir1 sleep 9
ispir1 dig -b 10.255.0.12 @10.255.0.8 cdn.alpha.test A +noall +answer
ispeu dig -b 10.255.0.7 @10.255.0.8 any.alpha.test A +short
ispir1 dig -b 10.255.0.12 @10.255.0.3 cdn.alpha.test A +subnet=10.255.0.0/24
ispir1 ip -j route get 203.0.113.1 from 10.255.0.12
```

The DNS site address should be `198.51.100.11`. Expect a lower TTL on a warm answer and a refreshed TTL after expiry. The last DNS command queries PowerDNS directly. For evidence of ECS on the resolver-to-authority hop, capture UDP port 53 on `t2eu` during a cold query through `pubdns`. All three client loopbacks fall in `10.255.0.0/24`. With ECS enabled, look for that subnet; with ECS disabled, look for the absence of the option. The returned site address alone cannot distinguish the modes.

To inspect the BGP decision, replace RUN with the absolute runtime directory printed at startup. At the Mininet prompt:

```text
ispir1 vtysh --vty_socket RUN/ispir1 -c "show bgp ipv4 unicast 203.0.113.1/32"
ispeu vtysh --vty_socket RUN/ispeu -c "show bgp ipv4 unicast 203.0.113.1/32"
exit
```

Compare the selected routes with the serving-site IDs from the automated run.

## 5. Repeat and check cleanup

Run both commands from step 3 again. A new run directory, successful first MISS, independent catchments and a second successful teardown check for leaked state. After normal exit, use `ps -eo pid,args` to verify that no process references the completed run's directory. Keep its files for diagnosis. If a check fails, inspect the named node's `service.log`, `bgpd.log` and `zebra.log`. For a cache failure also inspect its `access.log` and the corresponding origin's `access.log`. For an early startup failure check whether the VM's service confinement permits reading the generated configuration and writing to the reported runtime path.

## Interpreting results

The live checks establish the mapping, delivered object, and cache behavior for this fixture. Recovery experiments in PROJECT_PROPOSAL.md require separate failure injection and timed probes.

Software references: [PowerDNS Lua health checks and selection](https://doc.powerdns.com/authoritative/lua-records/functions.html), [Unbound configuration](https://unbound.docs.nlnetlabs.nl/en/latest/manpages/unbound.conf.html), [NGINX proxy cache](https://nginx.org/en/docs/http/ngx_http_proxy_module.html).
