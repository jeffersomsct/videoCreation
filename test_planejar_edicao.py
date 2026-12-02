import unittest

from planejar_edicao import build_context, validate_and_enrich_plan, parse_model_json, PlanningError


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.report = {
            "video": {"path": "videos/bruto/luzes_natal.mp4", "duration_seconds": 10.042, "width": 576, "height": 1024, "frame_rate": "24/1", "audio_codec": "aac"},
            "sampling": {"effective_interval_seconds": 0.5},
            "frames": [
                {"frame": "frame_00001.jpg", "time_seconds": 0.0, "text_blocks": [{"text": "Comente Led para Link...", "label": "text"}], "detections_groundingdino": [{"label": "christmas lights", "confidence": 0.41, "bbox_xyxy": [10, 20, 200, 300]}], "detections_picodet": []},
                {"frame": "frame_00002.jpg", "time_seconds": 0.5, "text_blocks": [], "detections_groundingdino": [{"label": "person", "confidence": 0.33, "bbox_xyxy": [20, 30, 100, 200]}], "detections_picodet": []},
            ],
            "text_segments": [{"text": "Comente Led para Link...", "categories": ["chamada_para_acao"], "first_seen_seconds": 0.0, "last_observed_seconds": 9.5, "appearances": 19}],
            "groundingdino_tracks": [{"track_id": 1, "label": "christmas lights", "first_seen_seconds": 0.0, "last_seen_seconds": 9.5, "frames_seen": 18, "mean_confidence": 0.38}],
            "scene_analysis": {"scenes": [{"scene_id": 1, "start_seconds": 0.0, "end_seconds": 10.042}], "cut_times_seconds": []},
        }
        self.plan = {
            "video_assessment": "Vídeo curto com demonstração contínua.",
            "creative_direction": "Manter o produto em destaque.",
            "selection_rationale": "A detecção de luzes aparece em vários quadros.",
            "recommended_target_duration_seconds": 10,
            "timeline": [{
                "source_start_seconds": 0,
                "source_end_seconds": 10,
                "speed_factor": 1,
                "framing": "preserve_original",
                "transition_after": "none",
                "visual_focus": "Luzes decorativas",
                "reason": "Trecho contínuo.",
                "evidence_times_seconds": [0, 0.5],
            }],
            "text_actions": [{
                "exact_text": "Comente Led para Link...",
                "category": "chamada_para_acao",
                "action": "review",
                "replacement_text": "",
                "start_seconds": 0,
                "end_seconds": 9.5,
                "reason": "Revisar CTA para o novo link.",
            }],
            "overlay_suggestions": [],
            "audio_action": "keep_original",
            "audio_reason": "Áudio não foi analisado semanticamente.",
            "uncertainties": [],
            "quality_checks": ["Conferir texto na exportação."],
        }

    def test_context_summarizes_report(self):
        context = build_context(self.report)
        self.assertEqual(context["video"]["duration_seconds"], 10.042)
        self.assertEqual(len(context["sampled_frames"]), 2)
        self.assertEqual(context["ocr_text_segments"][0]["text"], "Comente Led para Link...")

    def test_plan_adds_output_timeline(self):
        context = build_context(self.report)
        plan, warnings = validate_and_enrich_plan(self.plan.copy(), context, target_duration=10)
        self.assertEqual(plan["timeline"][0]["output_start_seconds"], 0.0)
        self.assertEqual(plan["timeline"][0]["output_end_seconds"], 10.0)
        self.assertEqual(plan["text_actions"][0]["action"], "review")
        self.assertEqual(warnings, [])

    def test_unknown_text_is_marked_for_review(self):
        context = build_context(self.report)
        plan_input = self.plan.copy()
        plan_input["text_actions"] = [dict(self.plan["text_actions"][0], exact_text="Texto que não existe")]
        plan, warnings = validate_and_enrich_plan(plan_input, context, target_duration=10)
        self.assertEqual(plan["text_actions"][0]["action"], "review")
        self.assertTrue(warnings)

    def test_invalid_timeline_fails(self):
        context = build_context(self.report)
        plan_input = self.plan.copy()
        plan_input["timeline"] = []
        with self.assertRaises(PlanningError):
            validate_and_enrich_plan(plan_input, context, target_duration=10)

    def test_parse_json_fenced(self):
        self.assertEqual(parse_model_json("```json\n{\"ok\": true}\n```"), {"ok": True})


if __name__ == "__main__":
    unittest.main(verbosity=2)
