#!/usr/bin/env python3
"""Build the Markdown report, CSV tables and charts from saved failover runs."""
import argparse
import csv
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from failover import SCENARIOS
from failover_analysis import MECHANISMS, analyze

INK, MUTED, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
# Validated for all pairs, so any two can touch. Used for sites and mechanisms.
SERIES = ("#257de0", "#f47230", "#00b894")
LABELS = dict(dns="DNS", anycast="Anycast")
# A flap injects several failures and multipath none, so neither has one recovery time.
NO_RECOVERY = ("flap", "multipath")
CAUSES = {"http:timeout": "no response", "http:refused": "connection refused", "http:reset": "connection reset",
          "http:errno-101": "network unreachable", "http:errno-113": "host unreachable",
          "http:truncated": "truncated response", "dns:timeout": "no DNS answer", "dns:rcode-2": "DNS SERVFAIL",
          "dns:no-address": "empty DNS answer"}


def read_lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def refresh(folder, result):
    """Recompute the metrics from raw rows, so a metric change needs no new run."""
    rows = [row for path in sorted(folder.glob("probe-*.jsonl")) for row in read_lines(path)]
    return dict(result, **analyze(rows, read_lines(folder / "events.jsonl"), result["settings"]))


def load(root):
    """Return {(scenario, ttl): [(folder, result), ...]} in matrix order."""
    runs = defaultdict(list)
    for path in sorted(Path(root).glob("*/run-*/result.json")):
        result = refresh(path.parent, json.loads(path.read_text()))
        runs[result["settings"]["scenario"], result["settings"]["ttl"]].append((path.parent, result))
    order = list(SCENARIOS)
    return dict(sorted(runs.items(), key=lambda item: (item[0][1], order.index(item[0][0]))))


def run_rows(runs):
    for (scenario, ttl), group in runs.items():
        for folder, result in group:
            control = result["control"]
            for mechanism in MECHANISMS:
                report = result["mechanisms"][mechanism]
                yield dict(
                    scenario=scenario, ttl=ttl, run=folder.name, mechanism=mechanism,
                    failed_site=result["settings"]["site"], requests=report["requests"],
                    failed=report["failed"], failed_fraction=report["failed_fraction"],
                    failed_before=report["failed_before"], outages=len(report["outages"]),
                    outage_start_s=report["outages"][0][0] if report["outages"] else None,
                    recovery_s=report["recovery_s"], stable_s=report["stable_s"],
                    outage_total_s=report["outage_total_s"],
                    clients_affected=report["clients_affected"], clients_recovered=report["clients_recovered"],
                    mapping_changes=report["mapping_changes"], clients_flipping=report["clients_flipping"],
                    classifications=" ".join(f"{k}={v}" for k, v in sorted(report["classifications"].items())),
                    rtt_before_ms=report["rtt_ms"]["before"], rtt_during_ms=report["rtt_ms"]["during"],
                    rtt_after_ms=report["rtt_ms"]["after"],
                    max_mean_before=report["load"]["before"]["max_mean"],
                    max_mean_after=report["load"]["after"]["max_mean"],
                    jain_before=report["load"]["before"]["jain"], jain_after=report["load"]["after"]["jain"],
                    detected_s=control["detected_s"], withdrawn_s=control["withdrawn_s"],
                    dns_steered_s=control["dns_steered_s"], first_route_change_s=control["first_route_change_s"],
                    last_route_change_s=control["last_route_change_s"], bgp_updates=control["bgp_updates"],
                    max_probe_lag_ms=result["max_probe_lag_ms"])


def client_rows(runs):
    for (scenario, ttl), group in runs.items():
        for folder, result in group:
            for mechanism in MECHANISMS:
                for client, report in result["mechanisms"][mechanism]["clients"].items():
                    yield dict(scenario=scenario, ttl=ttl, run=folder.name, mechanism=mechanism, client=client,
                               **dict(report, path=" ".join(report["path"])))


def write_table(path, rows):
    rows = list(rows)
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    return rows


def spread(values, digits=1, missing="not recovered"):
    """Format repetitions as median (min to max), and count runs without a value."""
    known = [value for value in values if value is not None]
    if not known:
        return missing
    text = f"{statistics.median(known):.{digits}f}"
    if max(known) != min(known):
        text += f" ({min(known):.{digits}f} to {max(known):.{digits}f})"
    if len(known) < len(values):
        text += f", {len(values) - len(known)}/{len(values)} {missing}"
    return text


def statistics_of(clients, key, digits, scale):
    return spread([client[key] * scale for client in clients if client[key] is not None], digits, "none")


def markdown(header, rows):
    lines = ["| " + " | ".join(header) + " |", "|" + " --- |" * len(header)]
    return "\n".join(lines + ["| " + " | ".join(map(str, row)) + " |" for row in rows]) + "\n"


def style(axis):
    axis.set_axisbelow(True)
    axis.tick_params(colors=MUTED, length=0, labelsize=9)
    for name, spine in axis.spines.items():
        spine.set_visible(name == "bottom")
        spine.set_color(AXIS)


def recovery_chart(plt, runs, path):
    """One dot per run, a range line per mechanism, and open dots for no recovery."""
    runs = {key: group for key, group in runs.items() if key[0] not in NO_RECOVERY}
    if not runs:
        return
    names = [f"{scenario}, TTL {ttl}" for scenario, ttl in runs]
    figure, axis = plt.subplots(figsize=(9, 0.62 * len(names) + 1.7))
    known = [result["mechanisms"][m]["recovery_s"] for group in runs.values() for _, result in group for m in MECHANISMS]
    edge = max([value for value in known if value is not None] + [1]) * 1.12
    for row, group in enumerate(runs.values()):
        for offset, mechanism, color in zip((-0.17, 0.17), MECHANISMS, SERIES):
            values = [result["mechanisms"][mechanism]["recovery_s"] for _, result in group]
            finite = [value for value in values if value is not None]
            if finite:
                axis.plot([min(finite), max(finite)], [row + offset] * 2, color=color, linewidth=2, alpha=0.45, zorder=2)
                axis.scatter(finite, [row + offset] * len(finite), s=52, color=color, edgecolor="white", linewidth=1.5, zorder=3)
            if len(finite) < len(values):
                axis.scatter([edge], [row + offset], s=52, facecolor="white", edgecolor=color, linewidth=2, zorder=3, clip_on=False)
                axis.annotate(f"{len(values) - len(finite)} of {len(values)} runs not recovered", (edge, row + offset), (8, 0),
                              textcoords="offset points", va="center", fontsize=8, color=MUTED, annotation_clip=False)
    axis.set_yticks(range(len(names)), names)
    axis.set_ylim(len(names) - 0.5, -0.5)
    axis.set_xlim(-edge * 0.02, edge)
    axis.grid(axis="x", color=GRID, linewidth=1)
    axis.set_xlabel("Seconds from failure to 95% of clients succeeding for 3 rounds", color=MUTED, fontsize=9)
    style(axis)
    axis.tick_params(axis="y", labelcolor=INK)
    handles = [plt.Line2D([], [], color=color, marker="o", linewidth=2, markersize=7, label=LABELS[name])
               for name, color in zip(MECHANISMS, SERIES)]
    axis.legend(handles=handles, loc="lower left", bbox_to_anchor=(0, 1), ncols=2, frameon=False, fontsize=9, labelcolor=MUTED)
    axis.set_title("Recovery time after each induced failure", loc="left", color=INK, fontsize=12, pad=26)
    figure.savefig(path, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(figure)


def markers(events, failure, scenario):
    """Pick the events to draw. A flap repeats, so only its first failure is marked."""
    names = dict(failure="multipath enabled" if scenario == "multipath" else "failure", detected="monitor detects", withdraw="route withdrawn", restore="repaired")
    seen = []
    for event in events:
        when = event["time"] - failure
        if event["kind"] == "authority" and when >= 0:
            label = "DNS answer changes"
        elif event["kind"] in names:
            label = names[event["kind"]]
        else:
            continue
        if label in [name for _, name in seen] or (scenario == "flap" and label != "failure"):
            continue
        if scenario == "withdraw" and label == "route withdrawn":
            continue
        seen.append((when, label))
    return seen


def timeline_chart(plt, folder, result, path):
    """Draw the serving site of every client over time, with failures in black."""
    settings = result["settings"]
    events = read_lines(folder / "events.jsonl")
    failure = next(event["time"] for event in events if event["kind"] == "failure")
    colors = dict(zip(settings["sites"], SERIES))
    clients = sorted(settings["homes"])
    if len(clients) > 8:  # Large topologies: keep the clients that the failure can move.
        clients = [name for name in clients if settings["site"] in settings["homes"][name].values()
                   or any(result["mechanisms"][m]["clients"][name]["mapping_changes"] for m in MECHANISMS)] or clients
    lanes = [(mechanism, client) for mechanism in MECHANISMS for client in clients]
    figure, axis = plt.subplots(figsize=(10, 0.36 * len(lanes) + 1.9))
    left, right = -10, 0
    for lane, (mechanism, client) in enumerate(lanes):
        cells = defaultdict(list)
        for row in read_lines(folder / f"probe-{client}.jsonl"):
            when = row["scheduled"] - failure
            if row["mechanism"] == mechanism and when >= left:
                cells[row["site"] if row["ok"] else None].append((when, settings["interval"]))
                right = max(right, when + settings["interval"])
        for site, spans in cells.items():
            height = 0.62 if site else 0.3
            axis.broken_barh(spans, (lane - height / 2, height), facecolor=colors.get(site, INK), linewidth=0)
    for index, (when, label) in enumerate(markers(events, failure, settings["scenario"])):
        axis.axvline(when, color=MUTED, linewidth=1.2, linestyle=(0, (5, 3)), zorder=4)
        axis.annotate(label if when == 0 else f"{label}, {when:.1f} s", (when, 1), (4, 4 + 11 * index), xycoords=("data", "axes fraction"),
                      textcoords="offset points", fontsize=8, color=MUTED)
    axis.set_yticks(range(len(lanes)), [f"{LABELS[m]}  {client}" for m, client in lanes])
    axis.set_ylim(len(lanes) - 0.5, -0.5)
    axis.set_xlim(left, right)
    axis.set_xlabel("Seconds since the failure", color=MUTED, fontsize=9)
    style(axis)
    axis.tick_params(axis="y", labelcolor=INK)
    handles = [plt.Rectangle((0, 0), 1, 1, color=color, label=f"served by {site}") for site, color in colors.items()]
    handles.append(plt.Rectangle((0, 0), 1, 1, color=INK, label="request failed"))
    axis.legend(handles=handles, loc="upper left", bbox_to_anchor=(0, -0.42 / (0.36 * len(lanes) + 0.6)),
                ncols=len(handles), frameon=False, fontsize=9, labelcolor=MUTED)
    axis.set_title(settings["scenario"] + (f" at {settings['site']}" if settings["site"] else "") + f", TTL {settings['ttl']} s", loc="left",
                   color=INK, fontsize=12, pad=52)
    figure.savefig(path, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(figure)


def draw(runs, root):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    folder = root / "charts"
    folder.mkdir(exist_ok=True)
    recovery_chart(plt, runs, folder / "recovery.png")
    for (scenario, ttl), group in runs.items():
        timeline_chart(plt, *group[0], folder / f"timeline-{scenario}-ttl{ttl}.png")


def report(runs, charts=True):
    """Describe only what the saved runs contain."""
    results = [result for group in runs.values() for _, result in group]
    settings = results[0]["settings"]

    def each(group, mechanism, *keys):
        values = []
        for _, result in group:
            value = result["mechanisms"][mechanism] if mechanism else result["control"]
            for key in keys:
                value = value[key]
            values.append(value)
        return values

    parts = ["# Failover report\n",
             f"{len(results)} live runs on `{settings['topology']}` with {len(settings['homes'])} clients and "
             f"sites {', '.join(settings['sites'])}. Each client sent one DNS-steered and one anycast request every "
             f"{settings['interval']} s with a {settings['timeout']} s limit. Values are the median over runs, with the "
             "range in brackets. Times are seconds after the failure.\n",
             "## Recovery\n",
             "Recovery is the start of the first three consecutive rounds in which at least 95% of clients receive a valid "
             "object, counted after service first drops. Zero means service never dropped. Outage adds up the time below that "
             "level. A flap injects several failures and multipath none, so they have no single recovery time.\n"]
    if charts:
        parts.append("![Recovery time for each scenario](charts/recovery.png)\n")
    header = ["Scenario", "TTL", "Runs", "Failed site"]
    parts.append(markdown(
        header + ["DNS recovery (s)", "Anycast recovery (s)", "DNS outage (s)", "Anycast outage (s)",
                  "DNS failed requests", "Anycast failed requests"],
        [[scenario, ttl, len(group), ", ".join(sorted({r["settings"]["site"] or "none" for _, r in group})),
          *("-" if scenario in NO_RECOVERY else spread(each(group, m, "recovery_s")) for m in MECHANISMS),
          *(spread(each(group, m, "outage_total_s"), missing="not recovered") for m in MECHANISMS),
          spread([100 * v for v in each(group, "dns", "failed_fraction")]) + "%",
          spread([100 * v for v in each(group, "anycast", "failed_fraction")]) + "%"]
         for (scenario, ttl), group in runs.items()]))
    parts.append("The failed share depends on how long each run was observed, so compare it only between rows with the same TTL.\n")

    causes = []
    for (scenario, ttl), group in runs.items():
        for mechanism in MECHANISMS:
            total = sum((Counter(value) for value in each(group, mechanism, "errors")), Counter())
            if total:
                causes.append([scenario, ttl, LABELS[mechanism],
                               ", ".join(f"{CAUSES.get(name, name)} {count}" for name, count in total.most_common())])
    parts.append("### Causes of failed requests\n")
    parts.append(markdown(["Scenario", "TTL", "Mechanism", "Requests by cause, all runs"], causes))

    parts.append("## Control plane\n")
    parts.append(markdown(
        ["Scenario", "TTL", "Monitor detects", "Route withdrawn", "Authority changes answer",
         "First route change", "Last route change", "Routers that changed", "BGP updates received"],
        [[scenario, ttl] + [spread(each(group, None, key), missing="none") for key in (
            "detected_s", "withdrawn_s", "dns_steered_s", "first_route_change_s", "last_route_change_s")]
         + [", ".join(sorted({name for value in each(group, None, "route_changes") for name in value})) or "none",
            spread(each(group, None, "bgp_updates"), 0)] for (scenario, ttl), group in runs.items()]))

    parts.append("## Client behavior\n")
    rows = []
    for (scenario, ttl), group in runs.items():
        for mechanism in MECHANISMS:
            labels = defaultdict(int)
            for value in each(group, mechanism, "classifications"):
                for label, count in value.items():
                    labels[label] += count
            final = Counter(client["final_site"] for value in each(group, mechanism, "clients")
                            for client in value.values() if client["affected"] and client["classification"] != "unavailable")
            rows.append([scenario, ttl, LABELS[mechanism],
                         ", ".join(f"{label} {count}" for label, count in sorted(labels.items())),
                         ", ".join(f"{site} {count}" for site, count in sorted(final.items())) or "none",
                         spread(each(group, mechanism, "mapping_changes"), 0)]
                        + [spread(each(group, mechanism, "rtt_ms", phase), missing="none") for phase in ("before", "after")]
                        + [spread(each(group, mechanism, "load", phase, "max_mean"), 2, "none") for phase in ("before", "after")])
    parts.append(markdown(["Scenario", "TTL", "Mechanism", "Client traces by class", "Final site of affected clients", "Mapping changes", "RTT before (ms)",
                           "RTT after (ms)", "Max/mean load before", "Max/mean load after"], rows))
    parts.append("RTT is the median TCP connect time of clients that used the failed site. Classes are defined in FAILOVER.md.\n")

    parts.append("## Flipping\n")
    parts.append("A second view of the same traces, inspired by Zhang et al., *Characterizing Anycast Flipping* (2025). A client is "
                 "flipping when more than 10% of its connections after the event miss its most used site. Rows are limited to "
                 "scenarios with at least one such client. The last four columns are medians over flipping clients.\n")
    rows = []
    for (scenario, ttl), group in runs.items():
        for mechanism in MECHANISMS:
            clients = [client for value in each(group, mechanism, "clients") for client in value.values()]
            flipping = [client for client in clients if client["flipping"]]
            if flipping:
                resets = sum(value.get("http:reset", 0) for value in each(group, mechanism, "errors"))
                rows.append([scenario, ttl, LABELS[mechanism], f"{len(flipping)} of {len(clients)}", resets] + [
                    statistics_of(flipping, key, digits, scale) for key, digits, scale in (
                        ("off_mode_share", 0, 100), ("mean_time_between_flips_s", 1, 1), ("extra_rtt_ms", 1, 1),
                        ("flips_per_minute", 1, 1))])
    parts.append(markdown(["Scenario", "TTL", "Mechanism", "Flipping client traces", "Connection resets", "Off main site (%)",
                           "Time between flips (s)", "Extra RTT off main site (ms)", "Flips per minute, whole run"], rows)
                 if rows else "No client was flipping in these runs.\n")

    if charts:
        parts.append("## Timelines\n")
        parts.append("Each chart shows the first run of a scenario. With more than eight clients, only those that used the failed "
                     "site or changed site are drawn.\n")
        for scenario, ttl in runs:
            parts.append(f"### {scenario}, TTL {ttl}\n\n{SCENARIOS[scenario]}\n\n"
                         f"![Serving site over time](charts/timeline-{scenario}-ttl{ttl}.png)\n")

    parts.append("## Validity\n")
    lag = max(result["max_probe_lag_ms"] for result in results)
    early = sum(result["mechanisms"][m]["failed_before"] for result in results for m in MECHANISMS)
    parts.append(f"- Largest delay between a probe's scheduled and actual start: {lag:.1f} ms.\n"
                 f"- Failed requests before the failure was injected: {early}.\n"
                 f"- Times are resolved to one probe round, {settings['interval']} s.\n"
                 "- The failure time is varied within one TTL, so the remaining lifetime of cached DNS answers differs between runs.\n"
                 "- Results describe this emulated topology and its timers, not the public Internet.\n")
    parts.append("Software: " + ", ".join(f"{name} {value}" for name, value in settings["versions"].items()) + ".\n")
    return "\n".join(parts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Output directory of run_failover.py")
    parser.add_argument("--no-charts", action="store_true", help="Skip charts, which need matplotlib")
    args = parser.parse_args()
    runs = load(args.root)
    if not runs:
        parser.error("No result.json files found")
    write_table(args.root / "runs.csv", run_rows(runs))
    write_table(args.root / "clients.csv", client_rows(runs))
    if not args.no_charts:
        draw(runs, args.root)
    (args.root / "REPORT.md").write_text(report(runs, not args.no_charts), encoding="utf-8")
    print("Saved", args.root / "REPORT.md")


if __name__ == "__main__":
    main()
