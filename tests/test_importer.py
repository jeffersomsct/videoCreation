import tempfile
import unittest
from pathlib import Path

from radar.db import initialize, connect
from radar.importer import import_csv


class ImporterTests(unittest.TestCase):
    def test_imports_and_updates_snapshot(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            db_path = root / "radar.db"
            csv_path = root / "dados.csv"
            csv_path.write_text(
                "source,external_id,kind,title,product_name,captured_at,views\n"
                "test,id-1,video,Video teste,Produto teste,2026-12-01T08:00:00-04:00,100\n"
                "test,id-1,video,Video teste,Produto teste,2026-12-01T12:00:00-04:00,250\n",
                encoding="utf-8",
            )
            initialize(db_path)
            result = import_csv(csv_path, db_path)
            self.assertEqual(result.errors, 0)
            with connect(db_path) as connection:
                content_count = connection.execute("SELECT COUNT(*) FROM contents").fetchone()[0]
                snapshot_count = connection.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
            self.assertEqual(content_count, 1)
            self.assertEqual(snapshot_count, 2)


if __name__ == "__main__":
    unittest.main()
