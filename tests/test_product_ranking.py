import tempfile
import unittest
from pathlib import Path

from radar.db import initialize
from radar.importer import import_csv
from radar.report import get_ranked_items


class ProductRankingTests(unittest.TestCase):
    def test_groups_videos_by_product_and_aggregates_metrics(self):
        project_root = Path(__file__).resolve().parents[1]
        csv_path = project_root / "dados" / "entrada" / "exemplo_demo.csv"
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "radar.db"
            initialize(db_path)
            result = import_csv(csv_path, db_path)
            self.assertEqual(result.errors, 0)

            ranked = get_ranked_items(str(db_path), "product")

            self.assertEqual(len(ranked), 2)
            by_name = {item["content"]["product_name"]: item for item in ranked}
            projector = by_name["Mini projetor portátil"]
            self.assertEqual(projector["video_count"], 2)
            self.assertEqual(projector["snapshot_count"], 4)
            self.assertEqual(projector["metrics"]["views"], 142500)
            self.assertEqual(projector["metrics"]["growth_views"], 14500)
            self.assertAlmostEqual(projector["metrics"]["views_per_hour"], 3625.0)

    def test_product_ranking_works_without_product_rows(self):
        project_root = Path(__file__).resolve().parents[1]
        csv_path = project_root / "dados" / "entrada" / "exemplo_demo.csv"
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "radar.db"
            initialize(db_path)
            import_csv(csv_path, db_path)
            ranked = get_ranked_items(str(db_path), "product")
            self.assertTrue(all(item["content"]["kind"] == "product" for item in ranked))


if __name__ == "__main__":
    unittest.main()
