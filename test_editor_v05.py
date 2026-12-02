import unittest
from pathlib import Path
import tempfile
import json

from detectar_produtos_video import extract_boxes, box_iou, track_detections, load_result_payload
from detectar_cenas import parse_showinfo_times


class GroundingTests(unittest.TestCase):
    def test_extract_boxes_current_paddlex_shape(self):
        payload = {"res": {"boxes": [
            {"coordinate": [1, 2, 20, 30], "label": "christmas lights", "score": 0.88},
            {"coordinate": [2, 3, 9, 10], "label": "person", "score": 0.20},
        ]}}
        boxes = extract_boxes(payload, 0.3)
        self.assertEqual(len(boxes), 1)
        self.assertEqual(boxes[0]["label"], "christmas lights")

    def test_extract_boxes_string_res(self):
        payload = {"res": "{'boxes': [{'coordinate': [1, 2, 4, 5], 'label': 'person', 'score': 0.8}]}"}
        boxes = extract_boxes(payload, 0.1)
        self.assertEqual(len(boxes), 1)
        self.assertEqual(boxes[0]["label"], "person")

    def test_iou(self):
        self.assertAlmostEqual(box_iou([0, 0, 10, 10], [0, 0, 10, 10]), 1.0)
        self.assertEqual(box_iou([0, 0, 1, 1], [3, 3, 4, 4]), 0.0)

    def test_tracks_same_label_overlapping_boxes(self):
        frames = [
            {"frame": "a.jpg", "time_seconds": 0.0, "detections": [{"label": "person", "confidence": .9, "bbox_xyxy": [0, 0, 20, 20]}]},
            {"frame": "b.jpg", "time_seconds": .5, "detections": [{"label": "person", "confidence": .8, "bbox_xyxy": [2, 2, 22, 22]}]},
        ]
        tracks = track_detections(frames)
        self.assertEqual(len(tracks), 1)
        self.assertEqual(frames[1]["detections"][0]["track_id"], 1)
        self.assertEqual(tracks[0]["frames_seen"], 2)

    def test_result_json_string(self):
        class Result:
            json = "{\"res\": {\"boxes\": []}}"
        self.assertIn("res", load_result_payload(Result()))


class SceneTests(unittest.TestCase):
    def test_parse_showinfo_times(self):
        log = "[showinfo] n: 0 pts_time:1.250 fmt:yuv\n[showinfo] n: 1 pts_time:2.500 fmt:yuv"
        self.assertEqual(parse_showinfo_times(log), [1.25, 2.5])


if __name__ == "__main__":
    unittest.main(verbosity=2)
