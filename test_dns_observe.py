import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cdn_stack import CDNStack
from dns_observe import annotate
from ecs_experiment import lookup
from model import Model


class ObservationTests(unittest.TestCase):
    def test_match(self):
        row = dict(hostname="cdn.alpha.test", started=1, ended=2)
        q = dict(time=1.1, hostname=row["hostname"], response=False, prefix="10.254.2.0/24")
        events = [q, dict(q, response=True, scope=24), dict(q, time=3), dict(q, hostname="other")]
        report = annotate(row, events)
        self.assertEqual(report["authority_queries"], 1)
        self.assertEqual(report["wire_scopes"], [24])
        self.assertEqual(report["wire_prefixes"], ["10.254.2.0/24"])
        self.assertEqual(annotate(row, [])["authority_queries"], 0)

    def test_trial(self):
        for ttl in (20, 60, 300):
            model = Model.load(Path(__file__).with_name("topology.stack.json"))
            model.config["cdn"].update(ttl=ttl, trial_record=True)
            with tempfile.TemporaryDirectory() as tmp:
                stack = CDNStack(model, tmp)
                stack.render_authority()
                zone = (stack.root / stack.authority / "alpha.test.zone").read_text()
                self.assertIn(f"$TTL {ttl}\n", zone)
                self.assertIn("trial IN A ", zone)

    @patch("ecs_experiment.run", return_value="cdn.alpha.test. 10 IN A 192.0.2.1")
    def test_timing(self, run):
        from unittest.mock import Mock
        row = lookup(Mock(resolver="10.0.0.1"), "cdn.alpha.test", "0.0.0.0/0")
        self.assertLessEqual(row["started"], row["ended"])
        self.assertIn("+subnet=0.0.0.0/0", run.call_args.args)


class CaptureChecks(unittest.TestCase):
    def test_expiry_evidence(self):
        from dns_observe import check_capture
        first = dict(phase="before", authority_queries=1, wire_scopes=[None])
        last = dict(first, phase="after_expiry", stale=False)
        check_capture([first, last], "0 packets dropped by kernel")
        for bad in (dict(last, authority_queries=0), dict(last, wire_scopes=[]),
                    dict(last, stale=True)):
            with self.assertRaises(RuntimeError):
                check_capture([first, bad], "")
        with self.assertRaises(RuntimeError):
            check_capture([first, last], "2 packets dropped by kernel")
