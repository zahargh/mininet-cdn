import unittest
from run_zahra import aggregate, plan


class RunnerTests(unittest.TestCase):
    def test_rounds(self):
        names = [name for _, name, _ in plan(3)]
        self.assertEqual(len(names), 58)
        self.assertEqual(names.count("offline"), 1)
        self.assertEqual(names.count("cache-revalidate"), 3)
        self.assertEqual(names.count("change-300-off"), 3)

    def test_statistics(self):
        result = aggregate({"a": [1, 2, 3], "b": [7]})
        self.assertEqual(result["a"]["mean"], 2)
        self.assertEqual(result["a"]["sample_sd"], 1)
        self.assertIsNone(result["b"]["sample_sd"])
