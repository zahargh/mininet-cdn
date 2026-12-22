import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lab import Lab
from model import Model


class ConvergenceTests(unittest.TestCase):
    def setUp(self):
        model = Model.load(Path(__file__).with_name("topology.stack.json"))
        self.lab = Lab(model, ".", "/usr/lib/frr", 8080)
        self.lab.nodes = {"t1eu": SimpleNamespace(name="t1eu")}
        self.summary = {"peers": {
            neighbor["ip"]: {"state": "Established"}
            for neighbor in model.neighbors["t1eu"]
        }}
        required = self.lab.required_prefixes("t1eu")
        self.table = {"routes": {prefix: [] for prefix in required}}
        self.kernel = [{"dst": prefix.removesuffix("/32")}
                       for prefix in sorted(required - set(model.origins["t1eu"]))]

    def wait_convergence(self):
        self.lab.vty = Mock(side_effect=[json.dumps(self.summary), json.dumps(self.table)])
        with patch("lab.run", return_value=json.dumps(self.kernel)), \
                patch("lab.time.monotonic", side_effect=[0, 0, 2]), \
                patch("lab.time.sleep"):
            self.lab.wait_convergence(1)

    def test_address_family_summary(self):
        self.wait_convergence()

    def test_wrapped_summary(self):
        self.summary = {"ipv4Unicast": self.summary}
        self.wait_convergence()

    def test_missing_peer_does_not_converge(self):
        self.summary["peers"].pop(next(iter(self.summary["peers"])))
        with self.assertRaisesRegex(RuntimeError, "BGP did not converge.*t1eu"):
            self.wait_convergence()

    def test_idle_peer_does_not_converge(self):
        next(iter(self.summary["peers"].values()))["state"] = "Idle"
        with self.assertRaisesRegex(RuntimeError, "BGP did not converge.*t1eu"):
            self.wait_convergence()

    def test_missing_bgp_prefix_does_not_converge(self):
        self.table["routes"].pop(next(iter(self.table["routes"])))
        with self.assertRaisesRegex(RuntimeError, "BGP did not converge.*t1eu"):
            self.wait_convergence()

    def test_missing_kernel_prefix_does_not_converge(self):
        self.kernel.pop()
        with self.assertRaisesRegex(RuntimeError, "BGP did not converge.*t1eu"):
            self.wait_convergence()


if __name__ == "__main__":
    unittest.main()
