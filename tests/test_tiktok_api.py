import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from radar.db import initialize, connect
from radar.tiktok_api import collect_tiktok_discovery


class TikTokAPITests(unittest.TestCase):
    @patch.dict("os.environ", {"TIKTOK_ACCESS_TOKEN": "token-test", "TIKTOK_ADVERTISER_ID": "adv-test"})
    @patch("radar.tiktok_api._get_json")
    def test_collects_hashtag_history_and_video_candidates(self, mocked_get):
        mocked_get.side_effect = [
            {
                "code": 0,
                "message": "OK",
                "data": {
                    "list": [{
                        "hashtag_id": "hash-1",
                        "hashtag_name": "achadinhos",
                        "category_name": "SHOPPING",
                        "trending_history": [
                            {"date": "2026-11-30", "views_daily": 10000},
                            {"date": "2026-12-01", "views_daily": 18000},
                        ],
                    }]
                },
            },
            {
                "code": 0,
                "message": "OK",
                "data": {
                    "list": [{
                        "hashtag_id": "hash-1",
                        "hashtag_name": "achadinhos",
                        "top_video_list": [{
                            "video_id": "video-1",
                            "share_url": "https://www.tiktok.com/@demo/video/video-1",
                        }],
                    }]
                },
            },
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "radar.db"
            initialize(db_path)
            result = collect_tiktok_discovery(str(db_path), max_hashtags=5)
            self.assertEqual(result["hashtags"], 1)
            self.assertEqual(result["historical_snapshots"], 2)
            self.assertEqual(result["videos"], 1)
            with connect(db_path) as connection:
                hashtag_count = connection.execute("SELECT COUNT(*) FROM contents WHERE kind='hashtag'").fetchone()[0]
                video_count = connection.execute("SELECT COUNT(*) FROM contents WHERE kind='video'").fetchone()[0]
                snapshot_count = connection.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
            self.assertEqual(hashtag_count, 1)
            self.assertEqual(video_count, 1)
            self.assertEqual(snapshot_count, 2)


if __name__ == "__main__":
    unittest.main()
