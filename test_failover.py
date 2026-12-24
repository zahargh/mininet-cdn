import socket
import struct
import subprocess
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from failover import route_handler
from failover_analysis import analyze, balance, classify, flip_report, outages
from failover_probe import encode_query, parse_answer, parse_response
from run_failover import plan


def trace(sites, client="c", mechanism="anycast", interval=1.0):
    """One character per round: a site letter, or '.' for a failed probe."""
    return [dict(client=client, mechanism=mechanism, round=i, scheduled=i * interval,
                 started=i * interval, ended=i * interval + 0.1, ok=s != ".", site=None if s == "." else s,
                 rtt_ms=None if s == "." else 10.0, stage="http",
                 error="timeout" if s == "." else None) for i, s in enumerate(sites)]


class ClassificationTests(unittest.TestCase):
    def test_labels(self):
        for sites, label in (
                ("AAAAAA", "stable"),
                ("AAA..BBBB", "single_failover"),
                ("AAA..BBBAAA", "failover_and_return"),
                ("AABBAABB", "flapping"),
                ("AABBCCCC", "multi_step"),
                ("AAA......", "unavailable"),
                ("......", "unavailable")):
            with self.subTest(sites=sites):
                self.assertEqual(classify(trace(sites)), label)

    def test_loss_without_remapping_is_stable(self):
        self.assertEqual(classify(trace("AA..AA.AA")), "stable")

    def test_slow_changes_are_not_flapping(self):
        slow = "A" * 40 + "B" * 40 + "A" * 40 + "B" * 40
        self.assertEqual(classify(trace(slow)), "multi_step")
        self.assertEqual(classify(trace(slow), window_s=100), "flapping")


class FlipTests(unittest.TestCase):
    def test_share_and_spacing(self):
        rows = trace("AABAABAAAA")
        for row in rows:
            row["rtt_ms"] = 60.0 if row["site"] == "B" else 10.0
        report = flip_report(rows)
        self.assertEqual((report["flips"], report["off_mode_share"], report["flipping"]), (4, 0.2, True))
        self.assertEqual((report["mean_time_between_flips_s"], report["extra_rtt_ms"], report["rtt_gap_ms"]), (1.333, 50, 50))

    def test_rare_change_is_not_flipping(self):
        self.assertFalse(flip_report(trace("A" * 19 + "B"))["flipping"])
        self.assertFalse(flip_report(trace("...."))["flipping"])

    def test_share_alone_cannot_separate_a_failover(self):
        # Half of the connections use each site, but there is only one change.
        rows = trace("AAAAABBBBB")
        self.assertTrue(flip_report(rows)["flipping"])
        self.assertEqual(classify(rows), "single_failover")


class RouteTests(unittest.TestCase):
    def test_balanced_route(self):
        seen = []
        timeline = SimpleNamespace(add=lambda kind, when, **fields: seen.append(fields["next_hop"]))
        handle = route_handler(timeline, "t1", "203.0.113.1")
        for line in ("203.0.113.1 nhid 9 via 10.0.0.2 dev a proto bgp metric 20",
                     "198.51.100.11 via 10.0.0.6 dev b proto bgp",
                     "203.0.113.1 nhid 12 proto bgp metric 20 \\\tnexthop via 10.0.0.6 dev b weight 1 \\\tnexthop via 10.0.0.2 dev a weight 1",
                     "Deleted 203.0.113.1 nhid 12 proto bgp metric 20"):
            handle(line, 0)
        self.assertEqual(seen, ["10.0.0.2", "10.0.0.2,10.0.0.6", None])


class RecoveryTests(unittest.TestCase):
    def test_success_before_the_outage_is_not_recovery(self):
        # The failure is at 2, but probes only start failing at 5.
        self.assertEqual(outages(trace("AAAAA...BBBB"), 2), [[5, 8]])

    def test_recovery_needs_three_consecutive_rounds(self):
        self.assertEqual(outages(trace("AA..BB.BBB"), 2), [[2, 7]])

    def test_no_outage_and_open_outage(self):
        self.assertEqual(outages(trace("AABBBB"), 2), [])
        self.assertEqual(outages(trace("AA...."), 2), [[2, None]])

    def test_every_client_counts(self):
        rows = trace("AA.BBBB", "x") + trace("AA...BBB", "y")
        self.assertEqual(outages(rows, 2), [[2, 5]])


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.rows = []
        for mechanism, sites in (("dns", "AAAA..BBBB"), ("anycast", "AAAA......")):
            self.rows += trace(sites, "x", mechanism) + trace("CCCCCCCCCC", "y", mechanism)
        self.events = [dict(kind="failure", time=4), dict(kind="detected", time=5.5),
                       dict(kind="route", node="t1", time=6), dict(kind="bgp-updates", time=9, count=7)]
        self.settings = dict(site="A", sites=["A", "B", "C"], interval=1.0)

    def test_mechanisms_are_separate(self):
        result = analyze(self.rows, self.events, self.settings)
        dns, anycast = (result["mechanisms"][name] for name in ("dns", "anycast"))
        self.assertEqual((dns["recovery_s"], anycast["recovery_s"]), (2, None))
        self.assertEqual((dns["outage_total_s"], anycast["outage_total_s"]), (2, None))
        self.assertEqual((dns["failed"], anycast["failed"]), (2, 6))
        self.assertEqual((dns["clients_affected"], dns["clients_recovered"]), (1, 1))
        self.assertEqual((anycast["clients_affected"], anycast["clients_recovered"]), (1, 0))
        self.assertEqual(anycast["errors"], {"http:timeout": 6})
        self.assertEqual(dns["clients"]["x"]["classification"], "single_failover")
        self.assertEqual(dns["clients"]["x"]["first_new_site_s"], 2)
        self.assertEqual(dns["clients"]["y"]["classification"], "stable")

    def test_rtt_uses_affected_clients(self):
        for row in self.rows:
            if row["ok"] and row["site"] == "C":
                row["rtt_ms"] = 99.0
        report = analyze(self.rows, self.events, self.settings)["mechanisms"]["dns"]
        self.assertEqual(report["rtt_ms"], dict(before=10.0, during=None, after=10.0))

    def test_control_timeline(self):
        control = analyze(self.rows, self.events, self.settings)["control"]
        self.assertEqual((control["detected_s"], control["withdrawn_s"]), (1.5, None))
        self.assertEqual(control["route_changes"], {"t1": 1})
        self.assertEqual(control["bgp_updates"], 7)

    def test_request_in_flight_counts_as_after(self):
        rows = trace("AAA.BBBB", mechanism="dns") + trace("AAA.BBBB")
        report = analyze(rows, [dict(kind="failure", time=3.05)], self.settings)["mechanisms"]["dns"]
        self.assertEqual((report["failed_before"], report["failed"]), (0, 1))
        self.assertEqual(report["outages"], [[0, 0.95]])

    def test_missing_evidence_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "no failure"):
            analyze(self.rows, [], self.settings)
        with self.assertRaisesRegex(ValueError, "no baseline"):
            analyze(self.rows, [dict(kind="failure", time=0)], self.settings)

    def test_balance(self):
        result = balance(trace("AAB."), ["A", "B", "C"])
        self.assertEqual(result["by_site"], {"A": 2, "B": 1, "C": 0})
        self.assertEqual((result["max_mean"], result["jain"]), (2.0, 0.6))


class PlanTests(unittest.TestCase):
    def test_matrix(self):
        jobs = plan(3)
        self.assertEqual((len(jobs), len(set(jobs))), (30, 30))
        self.assertEqual({ttl for scenario, ttl, _ in jobs if scenario == "withdraw"}, {20})
        self.assertEqual(len(plan(2, [20])), 14)
        self.assertEqual(plan(1, [20], ["flap"]), [("flap", 20, 1)])


class ProberTests(unittest.TestCase):
    def test_stops_on_a_signal(self):
        address = "127.0.0.1"
        command = [sys.executable, "-B", str(Path(__file__).with_name("failover_probe.py")), "--client", "c",
                   "--source", address, "--resolver", address, "--dns-name", "cdn.alpha.test",
                   "--anycast-name", "any.alpha.test", "--anycast-address", address, "--expect", "alpha",
                   "--port", "1", "--interval", "0.001", "--timeout", "0.1", "--start", str(time.monotonic())]
        processes = [subprocess.Popen(command, stdout=subprocess.PIPE, text=True) for _ in range(8)]
        try:
            for process in processes:
                self.assertIn('"ok": false', process.stdout.readline())
                process.terminate()
            for process in processes:
                process.communicate(timeout=10)
                self.assertEqual(process.returncode, 0)
        finally:
            for process in processes:
                process.kill()


class WireTests(unittest.TestCase):
    def reply(self, flags, records):
        query = encode_query("cdn.alpha.test", 7)
        return struct.pack("!6H", 7, flags, 1, len(records), 0, 0) + query[12:] + b"".join(
            b"\xc0\x0c" + struct.pack("!2HIH", kind, 1, 8, len(data)) + data for kind, data in records)

    def test_answer(self):
        address = socket.inet_aton("198.51.100.11")
        self.assertEqual(parse_answer(self.reply(0x8180, [(16, b"\x01x"), (1, address)])),
                         ("198.51.100.11", 8))

    def test_failures(self):
        with self.assertRaisesRegex(ValueError, "rcode-2"):
            parse_answer(self.reply(0x8182, []))
        with self.assertRaisesRegex(ValueError, "no-address"):
            parse_answer(self.reply(0x8180, []))

    def test_http(self):
        status, fields, body = parse_response(b"HTTP/1.1 200 OK\r\nX-CDN-Site: fra\r\n\r\nalpha\n")
        self.assertEqual((status, fields["x-cdn-site"], body), (200, "fra", b"alpha\n"))
        with self.assertRaises(ValueError):
            parse_response(b"HTTP/1.1 200 OK\r\n")


if __name__ == "__main__":
    unittest.main()
