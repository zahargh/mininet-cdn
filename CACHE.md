# HTTP cache freshness lab

Use the Linux Mininet environment in README.md. Each command launches a fresh
lab and uses only cache-version.txt. The first client pins each edge by IP.

    sudo python3 cache_trial.py --scenario cold
    sudo python3 cache_trial.py --scenario hot
    sudo python3 cache_trial.py --scenario partial
    sudo python3 cache_trial.py --scenario mixed
    sudo python3 cache_trial.py --scenario inconsistent
    sudo python3 cache_trial.py --scenario hot --purge fra ist
    sudo python3 cache_trial.py --scenario hot --purge all

Use --config copy.json and --provider alpha for a custom topology.
Add "cache": {"enabled": true, "ttl": 10, "size_mb": 16} inside
cdn.providers.alpha. Override any subset under routers.fra.cache.
Defaults are enabled, 60 seconds and 16 MiB. Disabled sites report DISABLED.
Use --timeout longer than the largest TTL and --interval for polling in seconds.

Cold warms none, hot warms all, partial warms the first sorted site and
mixed warms the rest. Baseline reads every site once, so all enabled edges
can hold v1 before publication of v2. Inconsistent warms all and invalidates
only the first sorted site on publication. Short TTLs may expire during setup.
Without purge, expiry triggers conditional validation against Nginx static
ETag and Last-Modified. A semantically stale v1 can still be an HTTP cache HIT.

Purge removes only the named object's flat cache file on selected edges
between requests using Mininet's shared filesystem. It depends on the
explicit Nginx key, unmodified URL and flat cache layout. This is a lab
operation, not an atomic broadcast or a watcher for arbitrary file changes.
DNS TTL and routing remain independent.

Find cache.jsonl and cache-summary.json under the printed runtime directory.
Ratios use all requests per phase, so HIT and MISS need not sum to one.
Latency includes curl process overhead. Origin counts include warmup and
conditional requests but exclude readiness queries. Each edge stops being
polled once fresh. First-fresh times are observed delays from publication,
including purge and polling. Their maximum is null if any edge times out.
Run python3 -m unittest test_cache_trial for offline tests.
