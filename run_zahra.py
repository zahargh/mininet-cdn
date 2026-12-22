"""Run the phase-two matrix sequentially on an isolated Ubuntu VM."""
import argparse
import json
import statistics
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def cases():
    dns = "ecs_experiment.py --observe"
    yield "offline", "-B -m unittest"
    yield "off", dns + " --no-ecs"
    yield "partial", dns + " --clients ispir1"
    for bits in (16, 24, 32):
        yield f"prefix-{bits}", dns + f" --bits {bits}" + (" --edges" if bits == 24 else "")
    for ttl in (20, 60, 300):
        for mode, flag in [("on", ""), ("off", " --no-ecs")]:
            yield f"change-{ttl}-{mode}", dns + f" --change --ttl {ttl}" + flag
    for scenario in ("cold", "hot", "partial", "mixed", "inconsistent", "revalidate"):
        yield "cache-" + scenario, "cache_trial.py --scenario " + scenario
    for target in ("fra", "all"):
        yield "purge-" + target, "cache_trial.py --purge " + target


def metrics(folder):
    cache = folder / "cache-summary.json"
    if cache.exists():
        data = json.loads(cache.read_text())
        for key, value in data.items():
            if key in ("baseline", "update", "revalidate", "reuse", "first_fresh_s"):
                for field, number in value.items():
                    yield key + "." + field, number
            elif key in ("consistency_s", "origin_requests", "origin_304"):
                yield key, value
    dns = folder / "ecs.jsonl"
    if dns.exists():
        rows = [json.loads(line) for line in dns.read_text().splitlines()]
        yield "authority_queries", sum(r["authority_queries"] for r in rows)
        for phase in sorted({r["phase"] for r in rows}):
            group = [r for r in rows if r["phase"] == phase]
            yield phase + ".lookup_ms", statistics.mean(r["lookup_ms"] for r in group)
            yield phase + ".ttl", statistics.mean(r["remaining_ttl"] for r in group)
            if "stale" in group[0]:
                yield phase + ".stale_ratio", statistics.mean(r["stale"] for r in group)


def aggregate(values):
    return {key: dict(n=len(nums), mean=statistics.mean(nums),
                      sample_sd=statistics.stdev(nums) if len(nums) > 1 else None,
                      values=nums) for key, nums in sorted(values.items())}


def plan(count):
    for index in range(1, count + 1):
        for name, args in cases():
            if index == 1 or name != "offline":
                yield index, name, args


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--list", action="store_true")
    options = parser.parse_args()
    if options.repeat < 1:
        parser.error("Use a positive repeat count")
    if options.list:
        for index, name, args in plan(options.repeat):
            print(index, name, args)
        return
    if not sys.platform.startswith("linux") or os.geteuid():
        sys.exit("Run sudo python3 run_zahra.py on Ubuntu")
    import dns.message
    import scapy.all
    import mininet
    for binary in ("tcpdump", "pdns_control", "pdns_server", "dig", "nginx", "unbound"):
        if not shutil.which(binary):
            sys.exit("Missing " + binary)
    os.chdir(Path(__file__).resolve().parent)
    root = Path(tempfile.mkdtemp(prefix="zahra-", dir="/tmp"))
    print(root, flush=True)
    failed = []
    values = {}
    for index, case, args in plan(options.repeat):
        name = f"round-{index:02d}/{case}"
        print("Running", name, flush=True)
        folder = root / name
        folder.mkdir(parents=True)
        log = folder / "run.log"
        with log.open("w") as out:
            result = subprocess.run([sys.executable, "-B", *args.split()],
                                    stdout=out, stderr=subprocess.STDOUT)
        match = re.search(r"Runtime configs, sockets, logs and results: (/tmp/cdn-\S+)", log.read_text())
        if match:
            source = Path(match[1])
            for pattern in ("*.json*", "*.pcap", "capture.log", "*/service.log", "*/access.log"):
                for item in source.glob(pattern):
                    shutil.copyfile(item, folder / (item.parent.name + "-" + item.name
                                                   if item.parent != source else item.name))
        status = "FAIL" if result.returncode else "OK"
        if result.returncode:
            failed.append(name)
        else:
            for field, number in metrics(folder):
                values.setdefault(case + "." + field, []).append(number)
        (root / "statistics.json").write_text(json.dumps(aggregate(values), indent=2))
        with (root / "summary.txt").open("a") as out:
            print(name, status, file=out)
        print(name, status, flush=True)
    archive = shutil.make_archive(str(root), "zip", root)
    if "SUDO_UID" in os.environ and "SUDO_GID" in os.environ:
        os.chown(archive, int(os.environ["SUDO_UID"]), int(os.environ["SUDO_GID"]))
    print("Results:", archive)
    if failed:
        sys.exit("Failed: " + ", ".join(failed))


if __name__ == "__main__":
    main()
