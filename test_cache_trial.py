import hashlib
import tempfile
import unittest
from pathlib import Path

from cache_trial import OBJECT, publish, purge, summarize, warm_sites
from cdn_stack import CDNStack, cache_policy
from model import Model


class CacheTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        model = Model.load(Path(__file__).with_name("topology.stack.json"))
        self.stack = CDNStack(model, self.root)
        self.spec = self.stack.providers["alpha"]
        self.spec["cache"] = {"ttl": 9, "size_mb": 7}
        model.routers["fra"]["cache"] = {"enabled": False}
        self.stack.render_content("alpha", self.spec)

    def test_policy(self):
        fra = (self.root / "fra/nginx.conf").read_text()
        dxb = (self.root / "dxb/nginx.conf").read_text()
        self.assertIn("proxy_cache off;", fra)
        for line in ("max_size=7m", "200 9s", "proxy_cache edge;", "proxy_cache_revalidate on;"):
            self.assertIn(line, dxb)
        for invalid in ({"ttl": True}, {"enabled": 1}, {"size_mb": 0}, {"unknown": 1}):
            with self.assertRaises(ValueError):
                cache_policy(invalid)

    def test_update(self):
        folder = self.root / self.spec["origin"] / "objects"
        publish(self.stack, "alpha", 1)
        first = (folder / OBJECT).stat().st_mtime
        publish(self.stack, "alpha", 2)
        self.assertGreater(int((folder / OBJECT).stat().st_mtime), int(first))
        self.assertEqual((folder / OBJECT).read_text().strip(), "alpha:v2")
        self.assertEqual((folder / "object.txt").read_text().strip(), "alpha")

    def test_invalidate(self):
        ip = self.stack.model.router_ids[self.spec["origin"]]
        key = hashlib.md5(f"{ip}:8081/{OBJECT}".encode(), usedforsecurity=False).hexdigest()
        for site in ("ist", "dxb"):
            folder = self.root / site / "cache"
            folder.mkdir()
            (folder / key).touch()
            (folder / "other").touch()
        with self.assertRaises(ValueError):
            purge(self.stack, "alpha", ["unknown"])
        self.assertEqual(purge(self.stack, "alpha", ["ist"]), ["ist"])
        self.assertEqual(purge(self.stack, "alpha"), ["dxb"])
        self.assertTrue((folder / "other").exists())

    def test_scenarios(self):
        names = self.stack.sites("alpha")
        self.assertEqual([len(warm_sites(names, s)) for s in
                          ("cold", "hot", "partial", "mixed", "inconsistent")], [0, 3, 1, 2, 3])

    def test_metrics(self):
        rows = [dict(phase="update", site=site, latency_ms=5, elapsed=t,
                     stale=old, status="HIT" if old else "EXPIRED")
                for site, t, old in [("fra", 1, True), ("ist", 2, False), ("fra", 3, False)]]
        self.assertIsNone(summarize(rows[:2])["consistency_s"])
        self.assertEqual(summarize(rows)["consistency_s"], 3)
        self.assertAlmostEqual(summarize(rows)["update"]["stale_ratio"], 1/3)


class RevalidationTests(unittest.TestCase):
    def test_unchanged(self):
        from cache_trial import verify_revalidation
        rows = [dict(site="fra", served=1, phase=p, status=s) for p, s in
                zip(("warm", "baseline", "revalidate", "reuse"), ("MISS", "HIT", "REVALIDATED", "HIT"))]
        verify_revalidation(rows, ["fra"], 1)
        with self.assertRaises(RuntimeError):
            verify_revalidation(rows, ["fra"], 0)
        rows[2]["status"] = "EXPIRED"
        with self.assertRaises(RuntimeError):
            verify_revalidation(rows, ["fra"], 1)
