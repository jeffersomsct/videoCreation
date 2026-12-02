import unittest

from radar.scoring import calculate_score


class ScoringTests(unittest.TestCase):
    def test_requires_two_snapshots(self):
        content = {"published_at": "2026-12-01T08:00:00-04:00"}
        snapshots = [{"captured_at": "2026-12-01T10:00:00-04:00", "views": 100, "likes": 10, "comments": 1, "shares": 2}]
        result = calculate_score(content, snapshots, 1)
        self.assertIsNone(result["opportunity_score"])
        self.assertEqual(result["confidence"], "aguardando 2ª coleta")

    def test_computes_growth_and_score(self):
        content = {"published_at": "2026-12-01T08:00:00-04:00"}
        snapshots = [
            {"captured_at": "2026-12-01T08:00:00-04:00", "views": 1000, "likes": 80, "comments": 5, "shares": 8},
            {"captured_at": "2026-12-01T12:00:00-04:00", "views": 5000, "likes": 400, "comments": 25, "shares": 50},
        ]
        result = calculate_score(content, snapshots, 2)
        self.assertEqual(result["growth_views"], 4000)
        self.assertEqual(result["views_per_hour"], 1000)
        self.assertIsNotNone(result["opportunity_score"])
        self.assertGreaterEqual(result["opportunity_score"], 0)
        self.assertLessEqual(result["opportunity_score"], 100)


if __name__ == "__main__":
    unittest.main()
