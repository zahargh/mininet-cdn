"""Optional rebuild from the original Wikimedia 2019 text/cache-t-00.gz."""
import gzip
import sys
from bisect import bisect_left
from collections import Counter
from pathlib import Path

# The nearest power of two to the day's request count divided by 600.
GROUPS = 16384
TARGET = 600
UPPER_BOUNDS = (1, 2, 5, 10, 20, 50)


def object_id(line):
    return int(line.split(b"\t", 2)[1])


def select_group(source):
    """Match the day's request shares by object frequency, keeping whole objects."""
    with gzip.open(source, "rb") as stream:
        next(stream)  # header
        frequencies = Counter(object_id(line) for line in stream)

    day = [0] * (len(UPPER_BOUNDS) + 1)
    groups = [[0] * len(day) for _ in range(GROUPS)]
    for key, count in frequencies.items():
        band = bisect_left(UPPER_BOUNDS, count)
        day[band] += count
        groups[key % GROUPS][band] += count

    def error(index):
        return sum(abs(n / TARGET - total / sum(day))
                   for n, total in zip(groups[index], day))

    candidates = [i for i, group in enumerate(groups) if sum(group) == TARGET]
    chosen = min(candidates, key=error)
    print(f"Day: {sum(day)} requests, {len(frequencies)} objects, bands {day}")
    print(f"Group {chosen} from {len(candidates)} candidates, bands {groups[chosen]}")
    return chosen


if __name__ == "__main__":
    source = Path(sys.argv[1])
    group = select_group(source)
    with gzip.open(source, "rb") as stream:
        header = next(stream)
        rows = [line for line in stream if object_id(line) % GROUPS == group]
    if len(rows) != TARGET:
        raise ValueError("Unexpected sample length")
    Path(sys.argv[2]).write_bytes(header + b"".join(rows))
