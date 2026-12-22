"""Measurement schema and analysis for DNS/anycast replica-selection studies.

The module accepts JSON or JSON-lines samples so real RIPE Atlas, BGPStream,
and local probe exporters can be added without changing the metrics.
"""

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class MeasurementSample:
    vantage: str
    mechanism: str
    target: str
    selected_site: str
    selected_rtt_ms: float
    candidate_rtt_ms: dict[str, float]
    as_path: tuple[int, ...] = ()
    traceroute: tuple[str, ...] = ()
    timestamp: str | None = None

    @classmethod
    def from_dict(cls, value):
        required = ("vantage", "mechanism", "target", "selected_site",
                    "selected_rtt_ms", "candidate_rtt_ms")
        missing = [key for key in required if key not in value]
        if missing:
            raise ValueError("Missing measurement fields: " + ", ".join(missing))
        if value["mechanism"] not in ("dns", "anycast"):
            raise ValueError("Mechanism must be dns or anycast")
        candidates = {str(site): float(rtt) for site, rtt in value["candidate_rtt_ms"].items()}
        if not candidates or any(rtt <= 0 for rtt in candidates.values()):
            raise ValueError("Candidate RTTs must be positive")
        if value["selected_site"] not in candidates:
            raise ValueError("Selected site must have a candidate RTT")
        return cls(
            vantage=str(value["vantage"]), mechanism=value["mechanism"],
            target=str(value["target"]), selected_site=str(value["selected_site"]),
            selected_rtt_ms=float(value["selected_rtt_ms"]), candidate_rtt_ms=candidates,
            as_path=tuple(int(asn) for asn in value.get("as_path", [])),
            traceroute=tuple(str(hop) for hop in value.get("traceroute", [])),
            timestamp=value.get("timestamp"),
        )

    def analyze(self):
        best_site, best_rtt = min(self.candidate_rtt_ms.items(), key=lambda item: item[1])
        absolute = self.selected_rtt_ms - best_rtt
        return {
            "vantage": self.vantage,
            "mechanism": self.mechanism,
            "target": self.target,
            "selected_site": self.selected_site,
            "best_site": best_site,
            "selected_rtt_ms": self.selected_rtt_ms,
            "best_rtt_ms": best_rtt,
            "absolute_inflation_ms": absolute,
            "relative_inflation": self.selected_rtt_ms / best_rtt,
            "suboptimal": self.candidate_rtt_ms[self.selected_site] > best_rtt,
            "as_path_length": len(self.as_path),
            "traceroute_hops": len(self.traceroute),
        }


def load_samples(path):
    text = Path(path).read_text(encoding="utf-8").strip()
    if not text:
        return []
    if text.startswith("["):
        values = json.loads(text)
    else:
        values = [json.loads(line) for line in text.splitlines() if line.strip()]
    return [MeasurementSample.from_dict(value) for value in values]


def summarize(samples):
    analyses = [sample.analyze() for sample in samples]
    by_mechanism = {}
    for analysis in analyses:
        by_mechanism.setdefault(analysis["mechanism"], []).append(analysis)

    def aggregate(values):
        if not values:
            return {"samples": 0, "mean_absolute_inflation_ms": None,
                    "mean_relative_inflation": None, "suboptimal_fraction": None}
        return {
            "samples": len(values),
            "mean_absolute_inflation_ms": sum(item["absolute_inflation_ms"] for item in values) / len(values),
            "mean_relative_inflation": sum(item["relative_inflation"] for item in values) / len(values),
            "suboptimal_fraction": sum(item["suboptimal"] for item in values) / len(values),
        }

    return {
        "samples": len(samples),
        "by_mechanism": {mechanism: aggregate(values) for mechanism, values in by_mechanism.items()},
        "observations": analyses,
    }
