import copy
import json
import unittest
from pathlib import Path

from model import Model
from preference import assign_preferences, rank_groups, trace_selected_site


FIXTURE = Path(__file__).with_name("topology.preference.json")


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.model = Model(copy.deepcopy(self.config))

    def test_policy_defaults_and_validation(self):
        plain = Model.load(Path(__file__).with_name("topology.stack.json"))
        self.assertEqual(plain.preference_policy["mode"], "relationship")
        self.assertFalse(plain.latency_preference)
        self.assertEqual(self.model.preference_policy["mode"], "latency")
        self.assertTrue(self.model.latency_preference)
        cases = [
            [],
            {"mode": "unknown"},
            {"samples": 0},
            {"samples": True},
            {"interval_s": 0},
            {"timeout_s": 0},
            {"tolerance_ms": -1},
            {"unknown": 1},
        ]
        for policy in cases:
            with self.subTest(policy=policy):
                config = copy.deepcopy(self.config)
                config["local_preference_policy"] = policy
                with self.assertRaises(ValueError):
                    Model(config)

    def test_latency_config_generates_per_neighbor_route_maps(self):
        self.assertIn("ip prefix-list ANYCAST_ALPHA seq 10 permit 203.0.113.1/32",
                      self.model.bgp_config("ispmh"))
        neighbors = {item["name"]: item for item in self.model.neighbors["ispmh"]}
        self.assertEqual(self.model.route_map_in(neighbors["t2eu"]), "IN_PROVIDER_T2EU")
        self.assertEqual(self.model.route_map_in(neighbors["t2tr"]), "IN_PEER_T2TR")
        config = self.model.bgp_config("ispmh")
        self.assertIn(f"neighbor {neighbors['t2eu']['ip']} route-map IN_PROVIDER_T2EU in", config)
        self.assertIn(f"neighbor {neighbors['t2tr']['ip']} route-map IN_PEER_T2TR in", config)
        self.assertIn(
            "route-map IN_PROVIDER_T2EU permit 10\n"
            " match ip address prefix-list ANYCAST_ALPHA\n"
            " set local-preference 100\n"
            " set community 65000:3\n", config)
        self.assertIn(
            "route-map IN_PROVIDER_T2EU permit 10000\n"
            " set local-preference 100\n"
            " set community 65000:3\n", config)
        overridden = self.model.bgp_config(
            "ispmh", {(neighbors["t2eu"]["ip"], "alpha"): 999999})
        self.assertIn(
            "route-map IN_PROVIDER_T2EU permit 10\n"
            " match ip address prefix-list ANYCAST_ALPHA\n"
            " set local-preference 999999\n", overridden)
        self.assertIn(
            "route-map IN_PROVIDER_T2EU permit 10000\n"
            " set local-preference 100\n", overridden)
        for invalid in (0, True, "10", 4294967296):
            with self.assertRaises(ValueError):
                self.model.bgp_config(
                    "ispmh", {(neighbors["t2eu"]["ip"], "alpha"): invalid})
        plain = Model.load(Path(__file__).with_name("topology.stack.json"))
        self.assertNotIn("ANYCAST_ALPHA", plain.bgp_config("t1eu"))
        self.assertIn(f"neighbor {plain.neighbors['t1eu'][0]['ip']} route-map IN-PEER in",
                      plain.bgp_config("t1eu"))

    def test_rtt_beats_relationship_role(self):
        candidates = [
            {"neighbor": "t2eu", "neighbor_ip": "10.0.0.6", "role": "provider", "site": "fra"},
            {"neighbor": "t2tr", "neighbor_ip": "10.0.0.10", "role": "customer", "site": "ist"},
            {"neighbor": "t1asia", "neighbor_ip": "10.0.0.2", "role": "peer", "site": "dxb"},
        ]
        rtts = {"fra": 5.0, "ist": 15.0, "dxb": 50.0}
        ordered, groups = assign_preferences(self.model, rtts, candidates, 0.5)
        self.assertEqual(groups, [["fra"], ["ist"], ["dxb"]])
        self.assertEqual([item["site"] for item in ordered], ["fra", "ist", "dxb"])
        values = [item["local_preference"] for item in ordered]
        self.assertEqual(len(set(values)), 3)
        self.assertGreater(values[0], values[1])
        self.assertGreater(values[1], values[2])

    def test_equal_rtt_uses_relationship_order(self):
        candidates = [
            {"neighbor": "a", "neighbor_ip": "10.0.0.1", "role": "provider", "site": "fra"},
            {"neighbor": "b", "neighbor_ip": "10.0.0.2", "role": "peer", "site": "ist"},
            {"neighbor": "c", "neighbor_ip": "10.0.0.3", "role": "customer", "site": "dxb"},
        ]
        rtts = {"fra": 10.0, "ist": 10.2, "dxb": 10.4}
        ordered, groups = assign_preferences(self.model, rtts, candidates, 0.5)
        self.assertEqual(len(groups), 1)
        self.assertEqual(set(groups[0]), {"fra", "ist", "dxb"})
        self.assertEqual([item["site"] for item in ordered], ["dxb", "ist", "fra"])
        values = [item["local_preference"] for item in ordered]
        self.assertGreater(values[0], values[1])
        self.assertGreater(values[1], values[2])

    def test_unreachable_site_ranks_last(self):
        rtts = {"fra": 10.0, "ist": None, "dxb": 50.0}
        self.assertEqual(rank_groups(rtts, 0.5), [["fra"], ["dxb"], ["ist"]])
        candidates = [
            {"neighbor": "a", "neighbor_ip": "10.0.0.1", "role": "provider", "site": "fra"},
            {"neighbor": "b", "neighbor_ip": "10.0.0.2", "role": "customer", "site": "ist"},
            {"neighbor": "c", "neighbor_ip": "10.0.0.3", "role": "peer", "site": "dxb"},
        ]
        ordered, _ = assign_preferences(self.model, rtts, candidates, 0.5)
        self.assertEqual([item["site"] for item in ordered], ["fra", "dxb", "ist"])
        ordered_dead, groups_dead = assign_preferences(
            self.model, {"fra": None, "ist": None, "dxb": None}, candidates, 0.5)
        self.assertEqual(groups_dead, [["dxb", "fra", "ist"]])
        self.assertEqual({item["site"] for item in ordered_dead}, {"fra", "ist", "dxb"})

    def test_tolerance_boundary(self):
        self.assertEqual(rank_groups({"a": 10.0, "b": 10.5}, 0.5), [["a", "b"]])
        self.assertEqual(rank_groups({"a": 10.0, "b": 10.6}, 0.5), [["a"], ["b"]])
        ordered, _ = assign_preferences(
            self.model, {"fra": 10.0, "ist": 10.6},
            [{"neighbor": "a", "neighbor_ip": "10.0.0.1", "role": "customer", "site": "ist"},
             {"neighbor": "b", "neighbor_ip": "10.0.0.2", "role": "provider", "site": "fra"}],
            0.5)
        self.assertEqual([item["site"] for item in ordered], ["fra", "ist"])

    def test_trace_site_follows_each_routers_best_path(self):
        plain = Model.load(Path(__file__).with_name("topology.stack.json"))
        prefix = "203.0.113.1/32"
        t1asia = plain.neighbors["t1asia"]
        t2gulf = plain.neighbors["t2gulf"]
        next_from_t1asia = next(item["ip"] for item in t1asia if item["name"] == "t2gulf")
        next_from_t2gulf = next(item["ip"] for item in t2gulf if item["name"] == "dxb")
        tables = {
            "t1asia": [{"peerId": next_from_t1asia, "bestpath": True}],
            "t2gulf": [{"peerId": next_from_t2gulf, "bestpath": True}],
        }

        class FakeLab:
            def vty(self, router, command):
                return json.dumps({"routes": {prefix: tables[router]}})

        self.assertEqual(
            trace_selected_site(FakeLab(), plain, "t1asia", prefix,
                                {"fra", "ist", "dxb"}, {}, {}),
            "dxb")


if __name__ == "__main__":
    unittest.main()
