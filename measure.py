#!/usr/bin/env python3
"""Analyze DNS/anycast measurement samples using the proposal metrics."""

import argparse
import json
from pathlib import Path

from measurement import load_samples, summarize


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples", type=Path, help="JSON array or JSON-lines measurement file")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = json.dumps(summarize(load_samples(args.samples)), indent=2) + "\n"
    if args.output:
        args.output.write_text(output, encoding="ascii")
    else:
        print(output, end="")


if __name__ == "__main__":
    main()
