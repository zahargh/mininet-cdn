#!/usr/bin/env python3
"""Run the failover matrix with repetitions, then write the report."""
import argparse
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from failover import SCENARIOS

ROOT = Path(__file__).resolve().parent
# Withdrawing only the anycast route leaves DNS clients alone, so TTL has no
# effect there. A longer TTL is tested only where the edge itself is lost.
TTL_SENSITIVE = ("crash", "link-down", "link-silent")


def cases(ttls=(20, 60)):
    """Run every scenario at the first TTL and the TTL-sensitive ones at the others."""
    for scenario in SCENARIOS:
        yield scenario, ttls[0]
    for ttl in ttls[1:]:
        for scenario in TTL_SENSITIVE:
            yield scenario, ttl


def plan(repeat, ttls=(20, 60), only=None):
    return [(scenario, ttl, index) for index in range(1, repeat + 1)
            for scenario, ttl in cases(ttls) if only is None or scenario in only]


def execute(job, root, extra):
    scenario, ttl, index = job
    name = f"{scenario}-ttl{ttl}/run-{index:02d}"
    folder = root / name
    folder.parent.mkdir(parents=True, exist_ok=True)
    # A private network namespace keeps Mininet's temporary interface names
    # apart when labs overlap, and away from the host network.
    command = ["unshare", "--net", sys.executable, "-B", str(ROOT / "failover.py"), "--scenario", scenario,
               "--ttl", str(ttl), "--seed", str(index), "--output", str(folder), *extra]
    begun = time.monotonic()
    log = folder.parent / f"{folder.name}.log"
    with log.open("w") as out:
        status = subprocess.run(command, stdout=out, stderr=subprocess.STDOUT, cwd=ROOT).returncode
    print(f"{'FAIL' if status else 'OK':4} {name} {time.monotonic() - begun:.0f}s", flush=True)
    return name, status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("failover-results"), help="New results directory")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--jobs", type=int, default=1, help="Labs to run at once. Check probe lag before trusting more than one")
    parser.add_argument("--only", nargs="+", choices=SCENARIOS)
    parser.add_argument("--ttls", nargs="+", type=int, default=[20, 60], metavar="TTL",
                        help="The first runs every scenario, the others only those that lose the edge")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("extra", nargs="*", help="After --, options passed to failover.py")
    args = parser.parse_args()
    if min(args.repeat, args.jobs, *args.ttls) < 1 or len(set(args.ttls)) != len(args.ttls):
        parser.error("Use positive counts and distinct TTLs")
    jobs = plan(args.repeat, args.ttls, args.only)
    if args.list:
        for job in jobs:
            print(*job)
        return
    if not sys.platform.startswith("linux") or os.geteuid():
        sys.exit("Run as root on Linux")
    root = args.output.resolve()
    root.mkdir(parents=True)
    with ThreadPoolExecutor(args.jobs) as pool:
        results = list(pool.map(lambda job: execute(job, root, args.extra), jobs))
    failed = [name for name, status in results if status]
    (root / "status.txt").write_text("".join(f"{name} {'FAIL' if status else 'OK'}\n" for name, status in results))
    if len(failed) < len(results):
        subprocess.run([sys.executable, "-B", str(ROOT / "failover_report.py"), str(root)], check=True)
    if "SUDO_UID" in os.environ:
        for path in (root, *root.rglob("*")):
            os.chown(path, int(os.environ["SUDO_UID"]), int(os.environ["SUDO_GID"]))
    print("Results:", root)
    if failed:
        sys.exit("Failed runs: " + ", ".join(failed))


if __name__ == "__main__":
    main()
