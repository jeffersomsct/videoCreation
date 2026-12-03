import unittest

from PIL import Image, ImageDraw

import preparar_substituicao as substituicao


class FillRectangleTypographyTests(unittest.TestCase):
    def test_long_line_reduces_font_to_fit_instead_of_condensing_letters(self):
        bbox = (1, 681, 463, 720)
        text = "Escreva LED nos comentários"
        lines = substituicao.layout_fill_rectangle(
            bbox,
            text,
            video_size=(576, 1024),
            max_font=96,
            min_font=14,
            readable_font=22,
            max_lines=3,
            spacing_px=6,
            line_colors=["#FFFFFF"],
            stroke_color="#0A0A0A",
            stroke_ratio=0.22,
            shadow=False,
            shadow_color="#000000",
            shadow_offset_ratio=0.35,
        )

        self.assertEqual(len(lines), 1)
        line = lines[0]
        measure = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
        text_bbox = measure.textbbox(
            (0, 0), text, font=line.font, stroke_width=line.stroke
        )
        measured_width = text_bbox[2] - text_bbox[0]

        self.assertLess(line.font_size, 32)
        self.assertLessEqual(
            measured_width,
            (bbox[2] - bbox[0])
            * (1 + substituicao.FILL_RECTANGLE_WIDTH_OVERFLOW),
        )
        self.assertGreaterEqual(line.bbox[0], 0)
        self.assertLessEqual(line.bbox[2], 576)

    def test_oversized_line_is_rendered_without_negative_tracking(self):
        text = "Escreva LED nos comentários"
        font = substituicao.find_heavy_font(32)
        actual, _, _ = substituicao._render_line_with_tracking(
            text,
            font,
            stroke=7,
            fill_color="#FFFFFF",
            stroke_color="#0A0A0A",
            target_width=100,
            render_scale=2,
        )
        natural, _ = substituicao._render_line_image(
            text,
            font,
            stroke=7,
            fill_color="#FFFFFF",
            stroke_color="#0A0A0A",
            render_scale=2,
        )

        self.assertEqual(actual.size, natural.size)

    def test_long_box_keeps_multiple_lines_when_one_line_would_be_too_short(self):
        lines = substituicao.layout_fill_rectangle(
            (66, 190, 501, 283),
            "Seu Natal não está completo",
            video_size=(576, 1024),
            max_font=96,
            min_font=14,
            readable_font=22,
            max_lines=3,
            spacing_px=6,
            line_colors=["#FFFFFF", "#FFD43B"],
            stroke_color="#0A0A0A",
            stroke_ratio=0.22,
            shadow=False,
            shadow_color="#000000",
            shadow_offset_ratio=0.35,
        )

        self.assertEqual(len(lines), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
