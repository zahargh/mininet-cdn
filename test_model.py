import copy
import json
import tempfile
import unittest
from pathlib import Path

from lab import Lab
from model import Model


CONFIG = Path(__file__).with_name("topology.stack.json")


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads(CONFIG.read_text(encoding="utf-8"))
        self.model = Model(copy.deepcopy(self.config))

    def test_counts_and_shared_asn(self):
        self.assertEqual(len(self.model.routers), 14)
        self.assertEqual(len(self.model.links), 13)
        self.assertEqual(len({router["asn"] for router in self.model.routers.values()}), 12)
        self.assertEqual({self.model.routers[name]["asn"] for name in ("fra", "ist", "dxb")}, {64600})

    def test_sites_have_only_one_provider(self):
        for site, provider in (("fra", "t2eu"), ("ist", "t2tr"), ("dxb", "t2gulf")):
            self.assertEqual([(neighbor["name"], neighbor["role"]) for neighbor in self.model.neighbors[site]], [(provider, "provider")])

    def test_expected_paths_and_delays(self):
        cases = [
            (["ispeu", "t2eu", "fra"], 6),
            (["ispir1", "irgw", "t1asia", "t2gulf", "dxb"], 52),
            (["ispir2", "irgw", "t1asia", "t1eu", "t2eu", "fra"], 88),
            (["fra", "t2eu", "t1eu", "origina"], 10),
        ]
        delays = {frozenset((link["a"], link["b"])): link["delay_ms"] for link in self.model.links}
        for path, expected in cases:
            self.assertEqual(2 * sum(delays[frozenset(pair)] for pair in zip(path, path[1:])), expected)

    def test_address_allocations(self):
        addresses = [link[key] for link in self.model.links for key in ("a_ip", "b_ip")]
        self.assertEqual(len(addresses), len(set(addresses)))
        self.assertEqual(self.model.router_ids["ispeu"], "10.255.0.7")
        self.assertEqual(self.model.router_ids["ispir1"], "10.255.0.12")
        for site in ("fra", "ist", "dxb"):
            self.assertIn("203.0.113.1/32", self.model.origins[site])
        for name in ("t1eu", "ispeu", "pubdns"):
            self.assertNotIn("203.0.113.1/32", self.model.origins[name])

    def test_preferences_and_ingress_retagging(self):
        config = self.model.bgp_config("t1asia")
        for role, preference, tag in (("CUSTOMER", 300, 1), ("PEER", 200, 2), ("PROVIDER", 100, 3)):
            self.assertIn(f"route-map IN-{role} permit 10\n set local-preference {preference}\n set community 65000:{tag}\n!", config)
        self.assertNotIn("additive", config)

    def test_export_policy(self):
        config = self.model.bgp_config("t1asia")
        self.assertIn("route-map OUT-CUSTOMER permit 10\n!", config)
        self.assertIn("route-map OUT-UPSTREAM permit 10\n match ip address prefix-list OWN", config)
        self.assertIn("route-map OUT-UPSTREAM permit 20\n match community FROM-CUSTOMER", config)
        self.assertIn("route-map OUT-UPSTREAM deny 100", config)
        self.assertIn("bgp community-list standard FROM-CUSTOMER permit 65000:1", config)
        for name in self.model.routers:
            generated = self.model.bgp_config(name)
            for neighbor in self.model.neighbors[name]:
                outbound = "OUT-CUSTOMER" if neighbor["role"] == "customer" else "OUT-UPSTREAM"
                self.assertIn(f"neighbor {neighbor['ip']} route-map {outbound} out", generated)
                self.assertIn(f"neighbor {neighbor['ip']} route-map IN-{neighbor['role'].upper()} in", generated)

    def test_no_static_routes_or_as_loop_override(self):
        for name in self.model.routers:
            config = self.model.bgp_config(name)
            self.assertNotIn("allowas-in", config)
            self.assertNotIn("as-override", config)
            self.assertNotIn("ip route ", config)
            self.assertIn("bgp ebgp-requires-policy", config)
            self.assertIn("bgp network import-check", config)

    def test_same_as_site_convergence_expectations(self):
        lab = Lab(self.model, ".", "/usr/lib/frr", 8080)
        self.assertNotIn("198.51.100.12/32", lab.required_prefixes("fra"))
        self.assertIn("198.51.100.11/32", lab.required_prefixes("fra"))
        self.assertIn("203.0.113.1/32", lab.required_prefixes("fra"))
        self.assertIn("198.51.100.12/32", lab.required_prefixes("ispir1"))

    def test_config_generation(self):
        with tempfile.TemporaryDirectory() as directory:
            self.model.write_configs(directory)
            self.assertEqual(len(list(Path(directory).glob("*/bgpd.conf"))), 14)
            self.assertEqual(len(list(Path(directory).glob("*/zebra.conf"))), 14)
            addressing = json.loads((Path(directory) / "addressing.json").read_text())
            self.assertEqual(addressing["router_ids"], self.model.router_ids)

    def test_link_overrides(self):
        self.config["links"][0]["bw_mbps"] = 50
        self.config["links"][0]["loss_pct"] = 0.5
        model = Model(self.config)
        self.assertEqual(model.links[0]["bw_mbps"], 50)
        self.assertEqual(model.links[0]["loss_pct"], 0.5)
        self.assertEqual(model.links[1]["bw_mbps"], 100)

    def test_invalid_links(self):
        for changes in ({"a": "missing"}, {"b": "t1eu"}, {"relationship": "unknown"}, {"delay_ms": -1}, {"bw_mbps": 0}, {"loss_pct": 101}, {"delay_ms": float("nan")}):
            with self.subTest(changes=changes):
                config = copy.deepcopy(self.config)
                config["links"][0].update(changes)
                with self.assertRaises(ValueError):
                    Model(config)

    def test_duplicate_and_disconnected_links(self):
        self.config["links"].append(dict(self.config["links"][0]))
        with self.assertRaises(ValueError):
            Model(self.config)
        self.config["links"] = self.config["links"][1:-1]
        with self.assertRaises(ValueError):
            Model(self.config)

    def test_invalid_preferences_timers_asns(self):
        cases = [("local_preference", "peer", 300), ("timers", "hold", 2), ("timers", "keepalive", 1.5)]
        for section, key, value in cases:
            config = copy.deepcopy(self.config)
            config[section][key] = value
            with self.assertRaises(ValueError):
                Model(config)
        self.config["routers"]["fra"]["asn"] = True
        with self.assertRaises(ValueError):
            Model(self.config)

    def test_invalid_service_addresses(self):
        for address in ("203.0.113.1/32", "198.51.100.12/32", "10.0.0.1/32", "10.255.0.7/32", "198.51.100.0/24"):
            config = copy.deepcopy(self.config)
            config["routers"]["fra"]["unicast"] = address
            with self.assertRaises(ValueError):
                Model(config)

    def test_same_as_link_rejected(self):
        self.config["links"].append({"a": "fra", "b": "ist", "relationship": "peer", "delay_ms": 1})
        with self.assertRaises(ValueError):
            Model(self.config)


if __name__ == "__main__":
    unittest.main()
