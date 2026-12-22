"""Run a bounded command inside a Mininet node."""
import subprocess


def run(node, *command):
    process = node.popen(list(command), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        output, error = process.communicate(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise RuntimeError(f"{node.name}: command timed out: {command}") from None
    if process.returncode:
        raise RuntimeError(f"{node.name}: {command}: {error.decode(errors='replace')}")
    return output.decode(errors="replace")
