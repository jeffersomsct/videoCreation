import unittest
from pathlib import Path

from project_paths import (
    PROJECT_ROOT, ANALISES_ROOT, VIDEOS_BRUTO, VIDEOS_PROCESSADOS,
    analysis_dir_for, editions_dir_for, processed_video_path, safe_stem,
)


class ProjectPathTests(unittest.TestCase):
    def test_video_paths_are_under_project(self):
        video = Path("luzes natal.mp4")
        self.assertEqual(analysis_dir_for(video), ANALISES_ROOT / "luzes natal")
        self.assertEqual(processed_video_path(video, 10), VIDEOS_PROCESSADOS / "luzes natal_vertical_10s.mp4")
        self.assertEqual(editions_dir_for(video), ANALISES_ROOT / "luzes natal" / "edicoes")

    def test_safe_stem_removes_windows_invalid_characters(self):
        self.assertEqual(safe_stem('produto: teste?'), 'produto_ teste_')


if __name__ == "__main__":
    unittest.main(verbosity=2)
