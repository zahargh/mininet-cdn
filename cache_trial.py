"""Controlled HTTP cache experiments on a fresh Mininet lab."""
import os
import time
from pathlib import Path
from tempfile import NamedTemporaryFile


OBJECT = "cache-version.txt"


def publish(stack, provider, version):
    """Replace only the experiment object, preserving the workload files."""
    if type(version) is not int or version < 1:
        raise ValueError("Expected positive version")
    origin = stack.providers[provider]["origin"]
    target = stack.root / origin / "objects" / OBJECT
    # Static Nginx validators use whole seconds and length.
    if target.exists():
        while int(time.time()) <= int(target.stat().st_mtime):
            time.sleep(0.05)
    with NamedTemporaryFile(dir=target.parent, delete=False) as out:
        out.write(f"{provider}:v{version}\n".encode())
    staged = Path(out.name)
    try:
        staged.chmod(0o644)
        os.replace(staged, target)
    finally:
        staged.unlink(missing_ok=True)
    return time.monotonic()
