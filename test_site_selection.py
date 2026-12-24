import copy
import json
import unittest

from model import Model
from preference import provider_sites
from site_selection import (candidate_subsets, choose_best_subset, score_subsets,
                            selection_algorithm)


class SiteSelectionTests(unittest.TestCase):
    def test_candidate_subsets(self):
        subsets = list(candidate_subsets(["ipalpha", "dxb", "fra", "ist"]))
        self.assertEqual(len(subsets), 15)
        self.assertEqual(len({tuple(item) for item in subsets}), 15)
        self.assertTrue(all(item for item in subsets))
        self.assertTrue(all(item == sorted(item) for item in subsets))

    def test_selects_best_mean_with_remaining_tradeoff(self):
        rtts = {
            "a": {"fra": 5.0, "ist": 50.0, "dxb": 40.0},
            "b": {"fra": 40.0, "ist": 30.0, "dxb": 10.0},
            "c": {"fra": 40.0, "ist": 10.0, "dxb": 60.0},
        }
        outcomes = {
            ("fra", "ist", "dxb"): {"a": "ist", "b": "dxb", "c": "ist"},
            ("fra", "dxb"): {"a": "fra", "b": "dxb", "c": "fra"},
            ("fra",): {"a": "fra", "b": "fra", "c": "fra"},
            ("ist",): {"a": "ist", "b": "ist", "c": "ist"},
            ("dxb",): {"a": "dxb", "b": "dxb", "c": "dxb"},
        }
        rows = score_subsets(outcomes, rtts)
        chosen = choose_best_subset(outcomes, rtts)
        self.assertEqual(chosen["sites"], ["fra", "dxb"])
        self.assertEqual(chosen["served"]["c"], "fra")
        by_sites = {tuple(row["sites"]): row for row in rows}
        self.assertAlmostEqual(by_sites[("fra", "dxb")]["mean_rtt_ms"], 55 / 3)
        self.assertAlmostEqual(by_sites[("ist",)]["mean_rtt_ms"], 30.0)

    def test_unreachable_site_excludes_subset(self):
        rtts = {"a": {"fra": 5.0, "ist": None}, "b": {"fra": 10.0, "ist": 20.0}}
        outcomes = {
            ("fra", "ist"): {"a": "ist", "b": "ist"},
            ("fra",): {"a": "fra", "b": "fra"},
            ("ist",): {"a": "ist", "b": "ist"},
        }
        chosen = choose_best_subset(outcomes, rtts)
        self.assertEqual(chosen["sites"], ["fra"])
        with self.assertRaises(RuntimeError):
            choose_best_subset({("fra", "ist"): {"a": "ist", "b": "ist"}}, rtts)

    def test_compare_fixture_has_expected_clients_and_sites(self):
        model = Model.load("topology.compare.json")
        self.assertEqual(sorted(provider_sites(model, "alpha")), ["dxb", "fra", "ist"])
        clients = {name for name, router in model.routers.items()
                   if router.get("role") == "client"}
        self.assertEqual(clients, {"ispeu", "ispir1", "ispir2", "ispmh",
                                   "ispmh2", "ispmh3", "ispeq", "isplocal"})
        self.assertIn("resell", model.routers)
        self.assertEqual(selection_algorithm(model), "exhaustive")

    def test_scale_fixture_has_more_sites_and_clients(self):
        model = Model.load("topology.scale.json")
        self.assertEqual(sorted(provider_sites(model, "alpha")),
                         ["dxb", "fra", "ist", "lon", "sin", "teh"])
        clients = {name for name, router in model.routers.items()
                   if router.get("role") == "client"}
        self.assertEqual(len(clients), 12)
        self.assertTrue({"isplon", "ispsin", "ispteh", "ispuk"} <= clients)
        self.assertEqual(selection_algorithm(model), "greedy")
        config = copy.deepcopy(model.config)
        config["site_selection"] = {"algorithm": "bad"}
        with self.assertRaises(ValueError):
            selection_algorithm(Model(config))
        config["site_selection"] = {"extra": 1}
        with self.assertRaises(ValueError):
            selection_algorithm(Model(config))


if __name__ == "__main__":
    unittest.main()
