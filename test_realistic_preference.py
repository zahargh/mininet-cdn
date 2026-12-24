import copy
import json
import unittest
from pathlib import Path

from model import Model
from realistic_preference import order_candidates, realistic_config


FIXTURE = Path(__file__).with_name("topology.compare.json")


class RealisticPreferenceTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.model = Model(copy.deepcopy(self.config))

    def candidates(self):
        return [
            {"neighbor": "t2tr", "neighbor_ip": "10.0.0.57", "role": "provider", "site": "ist"},
            {"neighbor": "resell", "neighbor_ip": "10.0.0.65", "role": "provider", "site": "fra"},
        ]

    def test_fixture_agents_and_validation(self):
        settings = realistic_config(self.model)
        self.assertEqual(settings, {
            "agents": ["ispmh", "ispmh2", "ispeq"],
            "min_gain_ms": 5.0,
            "cross_tier_gain_ms": 15.0,
            "protected_roles": ["customer"],
        })
        cases = [
            {"realistic_preference": {"agents": []}},
            {"realistic_preference": {"agents": ["missing"]}},
            {"realistic_preference": {"agents": ["ispeq", "ispeq"]}},
            {"realistic_preference": {"agents": ["ispeq"], "min_gain_ms": -1}},
            {"realistic_preference": {"agents": ["ispeq"], "cross_tier_gain_ms": -1}},
            {"realistic_preference": {"agents": ["ispeq"], "protected_roles": ["bad"]}},
            {"realistic_preference": {"agents": ["ispeq"], "extra": 1}},
            {"realistic_preference": []},
        ]
        for case in cases:
            with self.subTest(case=case):
                config = copy.deepcopy(self.config)
                config.update(case)
                with self.assertRaises(ValueError):
                    realistic_config(Model(config))

    def test_reorders_within_same_relationship_class(self):
        assignments, ordered, details, changed = order_candidates(
            self.model, {"ist": 50.0, "fra": 10.0}, self.candidates(),
            baseline_neighbor_ip="10.0.0.57", min_gain_ms=5.0)
        self.assertTrue(changed)
        self.assertTrue(details["reordered"])
        self.assertFalse(details["cross_tier"])
        self.assertEqual(ordered[0]["site"], "fra")
        self.assertEqual(ordered[1]["site"], "ist")
        self.assertGreater(assignments["10.0.0.65"], assignments["10.0.0.57"])

    def test_cross_tier_promotion_needs_threshold_and_respects_protected(self):
        candidates = [
            {"neighbor": "t1eu", "neighbor_ip": "10.0.0.1", "role": "peer", "site": "ist"},
            {"neighbor": "t2eu", "neighbor_ip": "10.0.0.2", "role": "provider", "site": "fra"},
        ]
        _, ordered, details, changed = order_candidates(
            self.model, {"ist": 50.0, "fra": 10.0}, candidates,
            baseline_neighbor_ip="10.0.0.1", min_gain_ms=5.0,
            cross_tier_gain_ms=15.0)
        self.assertTrue(changed)
        self.assertTrue(details["cross_tier"])
        self.assertEqual(ordered[0]["site"], "fra")
        _, ordered, _, changed = order_candidates(
            self.model, {"ist": 12.0, "fra": 10.0}, candidates,
            baseline_neighbor_ip="10.0.0.1", min_gain_ms=5.0,
            cross_tier_gain_ms=15.0)
        self.assertFalse(changed)
        self.assertEqual(ordered[0]["neighbor_ip"], "10.0.0.1")
        customer_candidates = [
            {"neighbor": "cust", "neighbor_ip": "10.0.0.1", "role": "customer", "site": "ist"},
            {"neighbor": "prov", "neighbor_ip": "10.0.0.2", "role": "provider", "site": "fra"},
        ]
        assignments, ordered, _, changed = order_candidates(
            self.model, {"ist": 50.0, "fra": 10.0}, customer_candidates,
            baseline_neighbor_ip="10.0.0.1", min_gain_ms=5.0,
            cross_tier_gain_ms=15.0, protected_roles=("customer",))
        self.assertFalse(changed)
        self.assertGreater(assignments["10.0.0.1"], assignments["10.0.0.2"])
        self.assertEqual(ordered[0]["role"], "customer")

    def test_same_tier_reorder_keeps_other_classes_below(self):
        candidates = [
            {"neighbor": "a", "neighbor_ip": "10.0.0.1", "role": "peer", "site": "ist"},
            {"neighbor": "b", "neighbor_ip": "10.0.0.2", "role": "peer", "site": "fra"},
            {"neighbor": "c", "neighbor_ip": "10.0.0.3", "role": "provider", "site": "dxb"},
        ]
        _, ordered, details, changed = order_candidates(
            self.model, {"ist": 50.0, "fra": 10.0, "dxb": 1.0}, candidates,
            baseline_neighbor_ip="10.0.0.1", min_gain_ms=5.0,
            cross_tier_gain_ms=100.0)
        self.assertTrue(changed)
        self.assertFalse(details["cross_tier"])
        self.assertEqual(ordered[0]["site"], "fra")
        peer_values = [item["local_preference"] for item in ordered
                       if item["role"] == "peer"]
        provider_values = [item["local_preference"] for item in ordered
                           if item["role"] == "provider"]
        self.assertGreater(min(peer_values), max(provider_values))

    def test_min_gain_threshold_keeps_baseline(self):
        _, ordered, _, changed = order_candidates(
            self.model, {"ist": 12.0, "fra": 10.0}, self.candidates(),
            baseline_neighbor_ip="10.0.0.57", min_gain_ms=5.0)
        self.assertFalse(changed)
        self.assertEqual(ordered[0]["neighbor_ip"], "10.0.0.57")
        _, _, _, changed = order_candidates(
            self.model, {"ist": 15.0, "fra": 10.0}, self.candidates(),
            baseline_neighbor_ip="10.0.0.57", min_gain_ms=5.0)
        self.assertTrue(changed)

    def test_unreachable_baseline_fails_over(self):
        _, ordered, _, changed = order_candidates(
            self.model, {"ist": None, "fra": 10.0}, self.candidates(),
            baseline_neighbor_ip="10.0.0.57", min_gain_ms=5.0)
        self.assertTrue(changed)
        self.assertEqual(ordered[0]["site"], "fra")
        _, _, _, changed = order_candidates(
            self.model, {"ist": None, "fra": None}, self.candidates(),
            baseline_neighbor_ip="10.0.0.57", min_gain_ms=5.0)
        self.assertFalse(changed)
        _, ordered, _, changed = order_candidates(
            self.model, {"ist": 10.0, "fra": None}, self.candidates(),
            baseline_neighbor_ip="10.0.0.57", min_gain_ms=5.0)
        self.assertFalse(changed)
        self.assertEqual(ordered[0]["site"], "ist")


if __name__ == "__main__":
    unittest.main()
