import csv
import json
import math
import shutil
import statistics
import subprocess
from collections import defaultdict
from pathlib import Path


def read(path):
    return json.loads(Path(path).read_text())


def table(path, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    print("Saved", path, flush=True)


def report_config(folder, region):
    # These are healthy-site measurements. Avoid PowerDNS 4.5.3's ifportup
    # crash without changing the source topology or the failover experiments.
    name = f"topology.{region}.json"
    config = read(name)
    if "withdrawal_check" in config["cdn"]:
        raise ValueError("Withdrawal tests need health checks. Use lab.py --check.")
    config["cdn"]["health_checks"] = False
    path = folder / name
    path.write_text(json.dumps(config, indent=2) + "\n")
    return path


def live(folder, program, *args):
    """Run only the original lab entry point with sudo. Save output as the user."""
    folder.mkdir()
    cmd = ["sudo", "/usr/bin/python3", "-u", program, "--timeout", "180", *map(str, args)]
    (folder / "command.json").write_text(json.dumps(cmd, indent=2))
    source = None
    with (folder / "run.log").open("w") as log, subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    ) as proc:
        for line in proc.stdout:
            print(line, end="", flush=True)
            log.write(line)
            if line.startswith("Runtime configs, sockets, logs and results: "):
                source = Path(line.partition(": ")[2].strip())
        status = proc.wait()
    if source is None:
        raise SystemExit(f"Lab did not start. Check {folder}/run.log")
    for filename in ("measurements.json", "plan.json", "objects.json", "workload.json", "addressing.json"):
        if (source / filename).is_file():
            shutil.copyfile(source / filename, folder / filename)
    if status:
        raise SystemExit(f"Run failed. Check {folder}/run.log and {source} for service logs.")


def capture_workload(folder, config, profile, mode, *flags):
    """Save raw responses and a breakdown by city, then return the recorded requests."""
    live(folder, "lab.py", "--config", config, "--workload", profile,
         "--delivery-mode", mode, *flags)
    rows = read(folder / "workload.json")
    plan = read(folder / "plan.json")
    if [[r["client"], r["object"]] for r in rows] != plan["requests"]:
        raise ValueError("Completed requests differ from plan")
    table(folder / "by-city.csv", by_city(rows, read(config)["routers"], profile, folder.name))
    return rows


def by_city(rows, routers, profile, run):
    groups = defaultdict(list)
    for row in rows:
        city = routers[row["client"]]["metro"]
        size = row["size_bytes"] if profile == "sizes" else "all"
        groups[city, row["method"], size, row["site"], row["cache"]].append(row)

    result = []
    for (city, method, size, site, cache), records in groups.items():
        times = sorted(r["request_seconds"] * 1000 for r in records)
        dns = [r["dns_seconds"] * 1000 for r in records]
        p95 = times[math.ceil(0.95 * len(times)) - 1]
        result.append(dict(run=run, city=city, method=method, size_bytes=size,
                           site=site, cache=cache, requests=len(times),
                           median_request_ms=round(statistics.median(times), 3),
                           p95_request_ms=round(p95, 3),
                           median_dns_ms=round(statistics.median(dns), 3)))
    return result
