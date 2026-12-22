import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from cdn_stack import CDNStack
from ecs_experiment import edge_rows, parse_answer, subnet
from model import Model


class ECSTests(unittest.TestCase):
    def setUp(self):
        self.model = Model.load(Path(__file__).with_name("topology.stack.json"))

    def test_prefix(self):
        a, b = "10.254.2.1", "10.254.2.2"
        self.assertEqual(subnet(a, 24, True), subnet(b, 24, True))
        self.assertNotEqual(subnet(a, 32, True), subnet(b, 32, True))
        self.assertEqual(subnet(a, 24, False), "0.0.0.0/0")

    def test_config(self):
        with tempfile.TemporaryDirectory() as root:
            for bits in (16, 24, 32):
                self.model.config["cdn"]["ecs_bits"] = bits
                stack = CDNStack(self.model, root)
                stack.render_resolver()
                conf = Path(root, stack.resolver, "unbound.conf")
                self.assertIn(f"max-client-subnet-ipv4: {bits}", conf.read_text())
                CDNStack(self.model, root, ecs=False).render_resolver()
                self.assertNotIn("subnet", conf.read_text())

    def test_invalid(self):
        for bits in (0, 33, True, "24"):
            self.model.config["cdn"]["ecs_bits"] = bits
            with self.assertRaises(ValueError):
                CDNStack(self.model, ".")

    def test_response(self):
        rr = "cdn.alpha.test. 7 IN A 192.0.2.1"
        self.assertIsNone(parse_answer(rr)["scope"])
        data = parse_answer("; CLIENT-SUBNET: 10.254.2.0/24/20\n" + rr)
        self.assertEqual((data["scope"], data["remaining_ttl"]), (20, 7))
        with self.assertRaises(RuntimeError):
            parse_answer("SERVFAIL")

    @patch("ecs_experiment.Client")
    def test_edges(self, client):
        stack = CDNStack(self.model, ".")
        fetch = client.return_value.fetch
        fetch.side_effect = [(site, state, "alpha", "") for site in stack.sites("alpha")
                             for state in ("MISS", "HIT")]
        rows = list(edge_rows(Mock(model=self.model, stack=stack)))
        self.assertEqual(len({r["path"] for r in rows}), 1)
        self.assertEqual([r["observed"] for r in rows], ["MISS", "HIT"] * len(stack.sites("alpha")))
