import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cdn_stack import CDNStack
from measurement import MeasurementSample
from model import Model
from stack_checks import Client

ROOT = Path(__file__).parent


class MeasurementTests(unittest.TestCase):
    def test_tied_minima(self):
        for selected in ("a", "b"):
            sample = MeasurementSample("client", "dns", "name", selected, 10, {"a": 10, "b": 10})
            self.assertFalse(sample.analyze()["suboptimal"])


class StackTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads((ROOT / "topology.stack.json").read_text())

    def test_alpha_advertisements_and_catchments(self):
        model = Model(self.config)
        anycast = "203.0.113.1/32"
        self.assertEqual({name for name, prefixes in model.origins.items() if anycast in prefixes},
                         {"fra", "ist", "dxb"})
        alpha = self.config["cdn"]["providers"]["alpha"]
        self.assertEqual(alpha["expected_catchment"],
                         {"ispeu": "fra", "ispir1": "dxb", "ispir2": "dxb"})
        self.assertEqual(model.origins["ispir1"], ["10.255.0.12/32", "10.254.2.1/32"])

    def test_separate_services_and_ecs_modes(self):
        model = Model(self.config)
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp).resolve()
            for ecs in (False, True):
                with self.subTest(ecs=ecs):
                    stack = CDNStack(model, directory, ecs=ecs)
                    stack.render()
                    resolver = (directory / "pubdns/unbound.conf").read_text()
                    self.assertEqual("subnetcache" in resolver, ecs)
                    self.assertEqual("send-client-subnet" in resolver, ecs)
                    self.assertEqual(resolver.count("stub-zone:"), 1)
                    self.assertIn('name: "alpha.test"', resolver)
                    self.assertIn("stub-addr: 10.255.0.3", resolver)
                    self.assertCountEqual([(node, cmd[0]) for node, cmd in stack.services], [
                        ("pubdns", "unbound"), ("t2eu", "pdns_server"), ("origina", "nginx"),
                        ("fra", "nginx"), ("ist", "nginx"), ("dxb", "nginx"),
                    ])
            origin = directory / "origina"
            conf = (origin / "nginx.conf").read_text()
            self.assertIn(f'root "{origin / "objects"}";', conf)
            self.assertIn(f'access_log "{origin}/access.log";', conf)
            self.assertIn("listen 10.255.0.14:8081;", conf)
            self.assertEqual((origin / "objects/object.txt").read_text(), "alpha\n")
            for site in ("fra", "ist", "dxb"):
                edge = (directory / site / "nginx.conf").read_text()
                self.assertIn("proxy_pass http://10.255.0.14:8081;", edge)
            zone = (directory / "t2eu/alpha.test.zone").read_text()
            self.assertIn("any IN A 203.0.113.1", zone)
            self.assertIn("p='198.51.100.11'", zone)
            self.assertIn("netmask({'10.254.2.0/24'})", zone)

    def test_http_probe_preserves_cache_status_case(self):
        client = Client.__new__(Client)
        client.node, client.address, client.port = object(), "10.255.0.7", 8080
        http = ("HTTP/1.1 200 OK\r\nX-CDN-Site: fra\r\nX-Cache: MISS\r\n"
                "X-CDN-Provider: alpha\r\n\r\nalpha\n")
        with patch("stack_checks.run", return_value=http):
            self.assertEqual(client.fetch("cdn.alpha.test", "198.51.100.11", "object.txt"),
                             ("fra", "MISS", "alpha", "alpha"))

    def test_resolver_live_config_and_cleanup(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            etc = root / "etc-unbound"
            etc.mkdir()
            lab = Mock()
            stacks = [CDNStack(Model(self.config), root / str(i)) for i in range(2)]
            for stack in stacks:
                stack.start(lab, etc)
                live = stack.resolver_config
                self.assertEqual(live.parent, etc)
                self.assertIn(f'directory: "{etc}"', live.read_text())
                self.assertEqual(live.read_bytes(), (stack.root / "pubdns/unbound.conf").read_bytes())
                self.assertEqual(lab.start_process.call_args.args[1][-1], str(live))
            self.assertNotEqual(stacks[0].resolver_config, stacks[1].resolver_config)
            stacks[0].remove_runtime_config()
            self.assertTrue(stacks[1].resolver_config.exists())
            stacks[1].remove_runtime_config()
            self.assertEqual(list(etc.iterdir()), [])

    def test_invalid_provider_mapping(self):
        self.config["cdn"]["providers"]["alpha"]["mappings"]["10.255.0.0/24"] = "origina"
        with self.assertRaisesRegex(ValueError, "provider"):
            CDNStack(Model(self.config), ".")


if __name__ == "__main__":
    unittest.main()
