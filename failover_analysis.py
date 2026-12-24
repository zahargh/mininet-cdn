"""Turn failover probe rows and control-plane events into metrics. No Mininet needed.

Times in the results are seconds relative to the first injected failure.
"""
import statistics
from collections import Counter, defaultdict

MECHANISMS = ("dns", "anycast")
LIVE_FRACTION = 0.95
STABLE_ROUNDS = 3


def site_runs(rows):
    """Compress successful probes into [site, first seen, last seen] runs."""
    runs = []
    for row in rows:
        if not row["ok"]:
            continue
        if runs and runs[-1][0] == row["site"]:
            runs[-1][2] = row["scheduled"]
        else:
            runs.append([row["site"], row["scheduled"], row["scheduled"]])
    return runs


def classify(rows, unavailable_s=5.0, flap_reversals=2, flap_changes=4, window_s=30.0):
    """Label one client trace.

    A reversal returns to the site used immediately before the current one. A
    failure followed by one repair is A-B-A, which has one reversal and is not a
    flap. Flapping needs repeated reversals, or many changes, inside one window.
    """
    if not rows:
        return "unavailable"
    runs = site_runs(rows)
    if not runs or rows[-1]["scheduled"] - runs[-1][2] >= unavailable_s:
        return "unavailable"
    changes = [run[1] for run in runs[1:]]
    if not changes:
        return "stable"
    reversals = [runs[i][1] for i in range(2, len(runs)) if runs[i][0] == runs[i - 2][0]]
    for times, limit in ((reversals, flap_reversals), (changes, flap_changes)):
        if any(times[i + limit - 1] - times[i] <= window_s for i in range(len(times) - limit + 1)):
            return "flapping"
    if len(changes) == 1:
        return "single_failover"
    return "failover_and_return" if runs[-1][0] == runs[0][0] else "multi_step"


def rounds(rows):
    """Return [(scheduled, success fraction)] in time order."""
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["round"]].append(row)
    return [(group[0]["scheduled"], sum(r["ok"] for r in group) / len(group))
            for _, group in sorted(grouped.items())]


def outages(rows, failure, live=LIVE_FRACTION, needed=STABLE_ROUNDS):
    """Find [start, end] outages after the failure.

    An outage starts at the first round below the live fraction. It ends at the
    first of `needed` consecutive rounds that meet it, or is open (end is None).
    Starting from the first bad round matters: right after a failure, probes can
    still succeed until the change reaches them.
    """
    found, start, good = [], None, []
    for when, fraction in rounds(rows):
        if when < failure:
            continue
        if fraction < live:
            start = when if start is None else start
            good = []
        elif start is not None:
            good.append(when)
            if len(good) == needed:
                found.append([start, good[0]])
                start, good = None, []
    if start is not None:
        found.append([start, None])
    return found


def median(values):
    values = [value for value in values if value is not None]
    return round(statistics.median(values), 3) if values else None


def balance(rows, sites):
    """Count successful requests per site. Sites are assumed to have equal capacity."""
    load = {site: 0 for site in sites}
    load.update(Counter(row["site"] for row in rows if row["ok"]))
    total, count = sum(load.values()), len(load)
    if not total:
        return dict(by_site=load, max_mean=None, jain=None)
    return dict(by_site=load, max_mean=round(max(load.values()) * count / total, 3),
                jain=round(total ** 2 / (count * sum(v * v for v in load.values())), 3))


def longest_failure(rows, interval):
    longest = current = 0
    for row in rows:
        current = 0 if row["ok"] else current + 1
        longest = max(longest, current)
    return round(longest * interval, 3)


def flip_report(rows, share_limit=0.1):
    """Describe flipping with metrics inspired by Zhang et al., Characterizing Anycast Flipping (2025).

    A flip is a change of site between consecutive successful requests. A client
    is flipping when more than 10% of its connections miss its most used site.
    That share ignores time order, so it complements classify().
    """
    good = [row for row in rows if row["ok"]]
    if not good:
        return dict(flips=0, off_mode_share=None, flipping=False, mean_time_between_flips_s=None,
                    extra_rtt_ms=None, rtt_gap_ms=None)
    mode = Counter(row["site"] for row in good).most_common(1)[0][0]
    other = [row["rtt_ms"] for row in good if row["site"] != mode]
    flips = [b["scheduled"] for a, b in zip(good, good[1:]) if a["site"] != b["site"]]
    share = len(other) / len(good)
    extra = median(other) - median(row["rtt_ms"] for row in good if row["site"] == mode) if other else None
    # With an even split the most used site is arbitrary, so also give the unsigned gap.
    typical = [median(row["rtt_ms"] for row in good if row["site"] == site) for site in {row["site"] for row in good}]
    return dict(flips=len(flips), off_mode_share=round(share, 4), flipping=share > share_limit,
                mean_time_between_flips_s=round((flips[-1] - flips[0]) / (len(flips) - 1), 3) if len(flips) > 1 else None,
                extra_rtt_ms=None if extra is None else round(extra, 3),
                rtt_gap_ms=round(max(typical) - min(typical), 3) if other else None)


def client_report(rows, failure, cut, failed_site, interval):
    before = [row for row in rows if row["scheduled"] < cut]
    after = [row for row in rows if row["scheduled"] >= cut]
    runs = site_runs(rows)
    span = rows[-1]["scheduled"] - rows[0]["scheduled"]
    home = Counter(row["site"] for row in before if row["ok"]).most_common(1)
    home = home[0][0] if home else None
    moved = next((row for row in after if row["ok"] and row["site"] != home), None)
    old = [row["scheduled"] for row in after if row["ok"] and row["site"] == failed_site]
    return dict(
        baseline_site=home, final_site=runs[-1][0] if runs else None,
        affected=home == failed_site, classification=classify(rows),
        path=[run[0] for run in runs], mapping_changes=max(0, len(runs) - 1),
        flips_per_minute=round(max(0, len(runs) - 1) * 60 / span, 3) if span else 0.0,
        longest_stable_s=round(max((run[2] - run[1] for run in runs), default=0), 3),
        requests=len(after), failed=sum(not row["ok"] for row in after),
        longest_failure_s=longest_failure(after, interval),
        first_new_site_s=round(moved["scheduled"] - failure, 3) if moved else None,
        last_failed_site_success_s=round(old[-1] - failure, 3) if old else None,
        rtt_before_ms=median(row["rtt_ms"] for row in before if row["ok"]),
        rtt_after_ms=median(row["rtt_ms"] for row in after if row["ok"] and row["site"] == runs[-1][0])
        if runs else None, **flip_report(after))


def mechanism_report(rows, failure, cut, failed_site, sites, interval):
    clients = defaultdict(list)
    for row in sorted(rows, key=lambda row: row["round"]):
        clients[row["client"]].append(row)
    reports = {name: client_report(group, failure, cut, failed_site, interval)
               for name, group in sorted(clients.items())}
    before = [row for row in rows if row["scheduled"] < cut]
    after = [row for row in rows if row["scheduled"] >= cut]
    gaps = outages(rows, cut)
    # A request in flight at the failure was sent just before it.
    gaps = [[max(a, failure), b] for a, b in gaps]
    relative = [[round(a - failure, 3), None if b is None else round(b - failure, 3)] for a, b in gaps]
    settled = cut if not gaps else gaps[-1][1]
    steady = [row for row in after if settled is not None and row["scheduled"] >= settled]
    changing = [row for row in after if settled is None or row["scheduled"] < settled]
    failed = [row for row in after if not row["ok"]]
    # Clients of other sites would hide the change in RTT.
    affected = {name for name, report in reports.items() if report["affected"]} or set(reports)

    def rtt(group):
        return median(row["rtt_ms"] for row in group if row["ok"] and row["client"] in affected)

    return dict(
        requests=len(after), failed=len(failed),
        failed_fraction=round(len(failed) / len(after), 4) if after else None,
        failed_before=sum(not row["ok"] for row in before),
        errors=dict(Counter(f"{row['stage']}:{row['error']}" for row in failed)),
        outages=relative,
        # Zero means service never dropped below the live fraction.
        recovery_s=relative[0][1] if relative else 0.0,
        stable_s=relative[-1][1] if relative else 0.0,
        outage_total_s=None if gaps and gaps[-1][1] is None else round(sum(b - a for a, b in gaps), 3),
        clients_affected=sum(report["affected"] for report in reports.values()),
        clients_recovered=sum(report["affected"] and report["classification"] != "unavailable"
                              for report in reports.values()),
        classifications=dict(Counter(report["classification"] for report in reports.values())),
        mapping_changes=sum(report["mapping_changes"] for report in reports.values()),
        clients_flipping=sum(report["flipping"] for report in reports.values()),
        rtt_ms=dict(before=rtt(before), during=rtt(changing), after=rtt(steady)),
        load=dict(before=balance(before, sites), after=balance(steady, sites)),
        clients=reports)


def control_report(events, failure):
    """Separate detection, withdrawal and forwarding changes on one timeline."""
    def first(kind):
        return next((round(e["time"] - failure, 3) for e in events
                     if e["kind"] == kind and e["time"] >= failure), None)

    routes = defaultdict(list)
    for event in events:
        if event["kind"] == "route" and event["time"] >= failure:
            routes[event["node"]].append(event)
    changes = [event["time"] for group in routes.values() for event in group]
    return dict(
        detected_s=first("detected"), withdrawn_s=first("withdraw"),
        dns_steered_s=first("authority"),
        route_changes={name: len(group) for name, group in sorted(routes.items())},
        first_route_change_s=round(min(changes) - failure, 3) if changes else None,
        last_route_change_s=round(max(changes) - failure, 3) if changes else None,
        bgp_updates=sum(e.get("count", 0) for e in events if e["kind"] == "bgp-updates"))


def analyze(rows, events, settings):
    failures = [event["time"] for event in events if event["kind"] == "failure"]
    if not failures:
        raise ValueError("The run has no failure event")
    failure = min(failures)
    # Requests in flight at the failure belong to it, not to the baseline.
    cut = min((row["scheduled"] for row in rows if row["ended"] >= failure), default=failure)
    if not any(row["scheduled"] < cut for row in rows):
        raise ValueError("The run has no baseline probes before the failure")
    lag = [row["started"] - row["scheduled"] for row in rows]
    return dict(
        settings=settings,
        control=control_report(events, failure),
        max_probe_lag_ms=round(max(lag) * 1000, 3),
        mechanisms={mechanism: mechanism_report(
            [row for row in rows if row["mechanism"] == mechanism], failure, cut,
            settings["site"], settings["sites"], settings["interval"]) for mechanism in MECHANISMS})
