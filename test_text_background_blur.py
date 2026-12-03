import unittest

from PIL import Image

from editor_video import build_text_overlay_filter
from preparar_substituicao import (
    apply_text_background_blur,
    create_text_blur_mask,
)


class TextBackgroundBlurTests(unittest.TestCase):
    def test_blur_mask_covers_bbox_with_soft_edges(self):
        mask = create_text_blur_mask([(20, 20, 40, 40)], (64, 64))

        self.assertEqual(mask.mode, "L")
        self.assertEqual(mask.getpixel((30, 30)), 255)
        self.assertEqual(mask.getpixel((0, 0)), 0)

    def test_blur_changes_masked_pixels_and_preserves_unmasked_pixels(self):
        frame = Image.new("RGBA", (64, 64), (0, 0, 0, 255))
        frame.putpixel((32, 32), (255, 255, 255, 255))
        mask = Image.new("L", frame.size, 0)
        mask.paste(255, (16, 16, 48, 48))

        result = apply_text_background_blur(frame, mask)

        self.assertNotEqual(result.getpixel((32, 32)), frame.getpixel((32, 32)))
        self.assertEqual(result.getpixel((0, 0)), frame.getpixel((0, 0)))

    def test_ffmpeg_graph_blurs_video_before_applying_text(self):
        graph = build_text_overlay_filter(
            576,
            1024,
            scale_overlay=False,
            use_blur_mask=True,
        )

        self.assertIn("gblur=sigma=12", graph)
        self.assertIn("maskedmerge", graph)
        self.assertIn("overlay=0:0", graph)


if __name__ == "__main__":
    unittest.main(verbosity=2)
