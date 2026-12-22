"""Run the phase-two matrix sequentially on an isolated Ubuntu VM."""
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
    for scenario in ("cold", "hot", "partial", "mixed", "inconsistent"):
        yield "cache-" + scenario, "cache_trial.py --scenario " + scenario
    for target in ("fra", "all"):
        yield "purge-" + target, "cache_trial.py --purge " + target


def main():
    if "--list" in sys.argv:
        for name, args in cases():
            print(name, args)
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
    for name, args in cases():
        print("Running", name, flush=True)
        folder = root / name
        folder.mkdir()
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
        with (root / "summary.txt").open("a") as out:
            print(name, status, file=out)
        print(name, status, flush=True)
    archive = shutil.make_archive(str(root), "zip", root)
    print("Results:", archive)
    if failed:
        sys.exit("Failed: " + ", ".join(failed))


if __name__ == "__main__":
    main()
