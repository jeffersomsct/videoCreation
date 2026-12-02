import json
import tempfile
import unittest
from pathlib import Path

import analisar_video as av


class TestVideoOCRHelpers(unittest.TestCase):
    def test_config_loads_model_and_pipeline_only(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'config.json'
            path.write_text(json.dumps({
                'hotkey': '<ctrl>+<alt>+t',
                'auto_copy': True,
                'model': {'pipeline_version': 'v1.6', 'device': None},
                'pipeline': {'use_layout_detection': True, 'temperature': 0.0}
            }), encoding='utf-8')
            config, resolved = av.load_config(path)
            self.assertEqual(config['model']['pipeline_version'], 'v1.6')
            self.assertTrue(config['pipeline']['use_layout_detection'])
            self.assertEqual(config['pipeline']['temperature'], 0.0)
            self.assertNotIn('hotkey', config)
            self.assertEqual(resolved, path)

    def test_extracts_layout_blocks_and_bbox(self):
        payload = {
            'parsing_res_list': [
                {'block_content': 'Oferta especial', 'block_label': 'text',
                 'block_bbox': [10, 20, 150, 60], 'block_id': 1, 'block_order': 1},
                {'block_content': '  ', 'block_label': 'text'}
            ]
        }
        blocks = av.extract_text_blocks(payload)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]['text'], 'Oferta especial')
        self.assertEqual(blocks[0]['bbox'], [10, 20, 150, 60])

    def test_fallback_text_extraction(self):
        blocks = av.extract_text_blocks({'some_result': {'rec_texts': ['Hello', 'World']}})
        self.assertEqual([b['text'] for b in blocks], ['Hello', 'World'])

    def test_merge_repeated_text_across_frames(self):
        frames = [
            {'time_seconds': 0.0, 'text_blocks': [{'text': 'Black Friday', 'label': 'text', 'bbox': [1, 2, 3, 4]}]},
            {'time_seconds': 0.5, 'text_blocks': [{'text': ' BLACK   FRIDAY ', 'label': 'text', 'bbox': [1, 2, 3, 4]}]},
            {'time_seconds': 1.0, 'text_blocks': []},
            {'time_seconds': 3.0, 'text_blocks': [{'text': 'Black Friday', 'label': 'text', 'bbox': [1, 2, 3, 4]}]},
        ]
        segments = av.merge_repeated_text(frames, 0.5)
        self.assertEqual(len(segments), 2)
        self.assertEqual(segments[0]['appearances'], 2)
        self.assertEqual(segments[0]['first_seen_seconds'], 0.0)
        self.assertEqual(segments[0]['last_observed_seconds'], 0.5)
        self.assertEqual(segments[0]['categories'], ['promocional'])

    def test_price_and_cta_classification(self):
        categories = av.classify_text("Oferta BLACK FRIDAY R$29 Link no Carrinho Laranja")
        self.assertEqual(categories, ["promocional", "preco", "chamada_para_acao"])

    def test_unsupported_sampling_controls_are_not_passed_to_predict(self):
        config = {
            "pipeline": {
                "use_layout_detection": True,
                "repetition_penalty": 1.0,
                "temperature": 0.0,
                "top_p": 1.0,
            }
        }
        args = av.prediction_args(config)
        self.assertNotIn("repetition_penalty", args)
        self.assertNotIn("temperature", args)
        self.assertNotIn("top_p", args)


if __name__ == '__main__':
    unittest.main(verbosity=2)
