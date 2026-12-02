import tempfile
import unittest
from pathlib import Path

from organizar_projeto import transfer_file, transfer_tree


class OrganizerTests(unittest.TestCase):
    def test_copy_file_keeps_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "source.txt"
            dst = root / "out" / "source.txt"
            src.write_text("hello", encoding="utf-8")
            transfer_file(src, dst, move=False, dry_run=False)
            self.assertTrue(src.is_file())
            self.assertEqual(dst.read_text(encoding="utf-8"), "hello")

    def test_move_tree_preserves_relative_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "old"
            (src / "quadros").mkdir(parents=True)
            (src / "quadros" / "frame.jpg").write_bytes(b"frame")
            dst = root / "new"
            records = transfer_tree(src, dst, move=True, dry_run=False)
            self.assertEqual(len(records), 1)
            self.assertTrue((dst / "quadros" / "frame.jpg").is_file())
            self.assertFalse(src.exists())

    def test_dry_run_does_not_create_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "source.txt"
            src.write_text("hello", encoding="utf-8")
            dst = root / "not-created" / "source.txt"
            transfer_file(src, dst, move=True, dry_run=True)
            self.assertTrue(src.is_file())
            self.assertFalse(dst.parent.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
