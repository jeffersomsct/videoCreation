
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import argparse
import subprocess


BASE_DIR = Path(__file__).resolve().parent

VIDEO = BASE_DIR / "videos" / "bruto" / "luzes_natal.mp4"

# Coordenadas do relatório OCR, na resolução original 576x1024.
TEXTOS = [
    {
        "bbox": (66, 190, 501, 283),
        "stroke": 10,
        "lines": [
            {
                "text": "PARA QUEM AMA",
                "color": "#FFFFFF",
                "width": 0.90,
                "y": 0.27,
                "max_font": 48,
                "min_font": 28,
            },
            {
                "text": "A MAGIA DO NATAL!",
                "color": "#FFD43B",
                "width": 0.98,
                "y": 0.73,
                "max_font": 48,
                "min_font": 28,
            },
        ],
    },
    {
        "bbox": (1, 665, 463, 745),
        "stroke": 9,
        "lines": [
            {
                "text": "DIGITE LED NOS",
                "color": "#FFFFFF",
                "width": 0.76,
                "y": 0.20,
                "max_font": 35,
                "min_font": 20,
            },
            {
                "text": "COMENTÁRIOS PARA O LINK",
                "color": "#FFD43B",
                "width": 0.99,
                "y": 0.44,
                "max_font": 35,
                "min_font": 18,
            },
        ],
    },
]
WIDTH = 576
HEIGHT = 1024

FONT_PATH = Path("C:/Windows/Fonts/arialbd.ttf")


def load_font(size):
    if not FONT_PATH.exists():
        raise FileNotFoundError(
            f"Fonte não encontrada: {FONT_PATH}"
        )

    return ImageFont.truetype(str(FONT_PATH), size)


def measure_lines(draw, lines, font, stroke):
    boxes = []

    for text, _ in lines:
        box = draw.textbbox(
            (0, 0),
            text,
            font=font,
            stroke_width=stroke,
        )
        boxes.append(box)

    width = max(box[2] - box[0] for box in boxes)
    height = sum(box[3] - box[1] for box in boxes)

    return width, height



def draw_text_block(image, item):
    draw = ImageDraw.Draw(image)

    x1, y1, x2, y2 = item["bbox"]

    area_width = x2 - x1
    area_height = y2 - y1

    stroke = item["stroke"]

    center_x = (x1 + x2) / 2

    for line in item["lines"]:
        text = line["text"]

        target_width = area_width * line["width"]

        selected_font = None
        selected_box = None

        # Cada linha recebe seu próprio tamanho de fonte.
        for size in range(
            line["max_font"],
            line["min_font"] - 1,
            -1,
        ):
            font = load_font(size)

            box = draw.textbbox(
                (0, 0),
                text,
                font=font,
                stroke_width=stroke,
            )

            text_width = box[2] - box[0]

            if text_width <= target_width:
                selected_font = font
                selected_box = box
                break

        if selected_font is None:
            raise ValueError(
                f"Não foi possível ajustar a linha: {text}"
            )

        box = selected_box

        text_width = box[2] - box[0]
        text_height = box[3] - box[1]

        # Centralização horizontal.
        x = center_x - text_width / 2 - box[0]

        # Posição vertical independente para cada linha.
        center_y = y1 + area_height * line["y"]

        y = center_y - text_height / 2 - box[1]

        draw.text(
            (x, y),
            text,
            font=selected_font,
            fill=line["color"],
            stroke_width=stroke,
            stroke_fill="#111111",
        )

        print(
            f"Linha: {text} | "
            f"Fonte: {selected_font.size} | "
            f"Largura: {text_width:.0f}px | "
            f"Posição: ({x:.0f}, {y:.0f})"
        )


def create_overlay(output_path):
    overlay = Image.new(
        "RGBA",
        (WIDTH, HEIGHT),
        (0, 0, 0, 0),
    )

    for item in TEXTOS:
        draw_text_block(overlay, item)

    overlay.save(output_path)

    print(f"Sobreposição criada: {output_path}")


def create_preview(video_path, overlay_path, output_path):
    frame_path = output_path.with_name("frame_original.png")

    command = [
        "ffmpeg",
        "-y",
        "-ss", "0.5",
        "-i", str(video_path),
        "-frames:v", "1",
        str(frame_path),
    ]

    subprocess.run(command, check=True)

    frame = Image.open(frame_path).convert("RGBA")
    overlay = Image.open(overlay_path).convert("RGBA")

    if frame.size != overlay.size:
        raise ValueError(
            f"Resolução inesperada: vídeo {frame.size}, "
            f"sobreposição {overlay.size}"
        )

    result = Image.alpha_composite(frame, overlay)
    result.convert("RGB").save(output_path)

    print(f"Prévia criada: {output_path}")


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--video",
        type=Path,
        default=VIDEO,
    )

    args = parser.parse_args()

    output_dir = BASE_DIR / "analises" / "luzes_natal"
    output_dir.mkdir(parents=True, exist_ok=True)

    overlay_path = output_dir / "sobreposicao_textos.png"
    preview_path = output_dir / "previa_substituicao.jpg"

    create_overlay(overlay_path)

    create_preview(
        args.video,
        overlay_path,
        preview_path,
    )


if __name__ == "__main__":
    main()
