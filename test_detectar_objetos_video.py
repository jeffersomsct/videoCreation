import unittest

import detectar_objetos_video as dv


class TestObjectDetectionHelpers(unittest.TestCase):
    def test_extract_boxes_documented_paddlex_shape(self):
        payload = {
            "res": {
                "boxes": [
                    {"cls_id": 0, "label": "person", "score": 0.91,
                     "coordinate": [10, 20, 110, 220]},
                    {"cls_id": 1, "label": "bicycle", "score": 0.8,
                     "coordinate": [0, 0, 50, 60]},
                ]
            }
        }
        boxes = dv.extract_boxes(payload)
        self.assertEqual(len(boxes), 2)
        self.assertEqual(boxes[0]["label"], "person")
        self.assertEqual(boxes[0]["bbox_xyxy"], [10.0, 20.0, 110.0, 220.0])
        self.assertEqual(boxes[0]["width"], 100.0)
        self.assertEqual(boxes[0]["height"], 200.0)

    def test_extract_boxes_invalid_coordinates_skipped(self):
        payload = {"res": {"boxes": [
            {"label": "bad", "score": 0.9, "coordinate": [1, 2, 3]},
            {"label": "good", "score": 0.7, "coordinate": [1, 2, 30, 40]},
        ]}}
        boxes = dv.extract_boxes(payload)
        self.assertEqual(len(boxes), 1)
        self.assertEqual(boxes[0]["label"], "good")

    def test_summary_counts_classes_and_people(self):
        frames = [
            {"frame": "a.jpg", "detections": [
                {"label": "person", "confidence": 0.9},
                {"label": "chair", "confidence": 0.8},
            ]},
            {"frame": "b.jpg", "detections": [
                {"label": "person", "confidence": 0.7},
            ]},
        ]
        summary = dv.summarize(frames)
        self.assertEqual(summary["total_detections"], 3)
        self.assertEqual(summary["person_detections"], 2)
        self.assertEqual(summary["frames_with_person"], 2)
        self.assertEqual(summary["classes"][0]["label"], "person")

    def test_load_frames_from_report(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "quadros").mkdir()
            (root / "quadros" / "quadro_00000.jpg").write_bytes(b"fake")
            report = root / "relatorio_ocr_video.json"
            report.write_text(json.dumps({"frames": [
                {"frame": "quadro_00000.jpg", "time_seconds": 1.25}
            ]}), encoding="utf-8")
            frames, analysis_dir = dv.load_frames(report, 0.5, 0.0)
            self.assertEqual(len(frames), 1)
            self.assertEqual(frames[0]["time_seconds"], 1.25)
            self.assertEqual(analysis_dir, root)


if __name__ == "__main__":
    unittest.main(verbosity=2)
