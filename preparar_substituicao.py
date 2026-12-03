"""preparar_substituicao.py

Gera uma camada PNG transparente com textos substitutos sobrepostos a um vídeo.

Fluxo:
1. Lê o relatório OCR produzido pelo PaddleOCR-VL (analisar_video.py).
2. Lê as substituições produzidas pelo Qwen (testar_textos_qwen.py).
3. Associa cada texto original do OCR à respectiva substituição.
4. Calcula a composição tipográfica por linha (fonte, largura, posição e
   contorno independentes por linha).
5. Gera sobreposicao_textos.png, mascara_blur_textos.png e
   previa_substituicao.jpg (sobre um quadro real do vídeo).

Princípios:
- Sem coordenadas ou textos fixos no código: tudo vem dos JSONs.
- Sem inpainting, sem reconstrução de fundo, sem tarjas automáticas.
- A linha mais comprida é ancorada sobre a região do texto original.
- As demais linhas são empilhadas acima/abaixo sem sobreposição vertical,
   usando métricas reais da fonte (incluindo contorno).
- Funciona com qualquer vídeo, desde que os dois JSONs estejam disponíveis.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from PIL import Image, ImageDraw, ImageFont, ImageFilter

try:
    from project_paths import analysis_dir_for, resolve_video_input
except ImportError:  # compatibilidade caso project_paths ainda não exista
    def analysis_dir_for(video: str | Path) -> Path:
        stem = Path(video).stem
        return Path(__file__).resolve().parent / "analises" / stem

    def resolve_video_input(value: str | Path) -> Path:
        candidate = Path(value).expanduser()
        if candidate.is_file():
            return candidate.resolve()
        base = Path(__file__).resolve().parent
        return (base / value).resolve()


# ---------------------------------------------------------------------------
# Configuração visual padrão
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DEFAULT_VIDEO = BASE_DIR / "videos" / "bruto" / "luzes_natal.mp4"
DEFAULT_OCR_REPORT = BASE_DIR / "analises" / "luzes_natal" / "relatorio_ocr_video.json"
DEFAULT_SUBSTITUTIONS = BASE_DIR / "analises" / "qwen_video" / "substituicao_textos.json"
DEFAULT_OUTPUT_DIR = BASE_DIR / "analises" / "luzes_natal"

# Paleta e contorno padrão. Cada linha pode receber cor independente; quando
# não houver cor explícita, as linhas alternam entre branco e amarelo.
DEFAULT_LINE_COLORS = ["#FFFFFF", "#FFD43B", "#FFFFFF", "#FFD43B"]
DEFAULT_STROKE_COLOR = "#0A0A0A"

# Limites de tamanho de fonte. São bandas amplas: o tamanho real de cada
# linha é calculado a partir da largura-alvo (fração da largura do bbox).
DEFAULT_MAX_FONT = 96
DEFAULT_MIN_FONT = 14
DEFAULT_READABLE_FONT = 22      # abaixo disso, linhas ficam ilegíveis; tenta mais linhas
DEFAULT_WIDTH_RATIO = 1.0       # cobrir até 100% da largura do bbox original
DEFAULT_MAX_LINES = 3           # tentar 1, 2 e no máximo 3 linhas
DEFAULT_SPACING_PX = 6          # espaçamento vertical extra entre linhas
DEFAULT_STROKE_RATIO = 0.22     # contorno = max(4, int(font_size * ratio))

# Modo preenchimento vertical: quando o bloco novo é mais baixo que o bbox
# do texto antigo (típico quando o texto novo tem menos linhas que o antigo),
# o módulo amplia a fonte até preencher a altura do retângulo antigo,
# distribui as linhas pela altura do bbox, engrossa o contorno e adiciona
# sombra para cobrir o máximo possível do texto antigo.
DEFAULT_VERTICAL_FILL = True
DEFAULT_VERTICAL_FILL_TOLERANCE = 0.92   # se bloco < 92% da altura do bbox, ativa
DEFAULT_VERTICAL_FILL_WIDTH_OVERFLOW = 1.12  # permite largura até 112% do bbox ao ampliar
DEFAULT_VERTICAL_STROKE_BOOST = 1.45    # multiplica contorno quando ainda cabe
DEFAULT_SHADOW = True
DEFAULT_SHADOW_COLOR = "#000000"
DEFAULT_SHADOW_OFFSET_RATIO = 0.35      # offset da sombra = stroke * ratio

# Modo preencher retângulo (fill_rectangle): a fonte considera a altura e a
# largura real do texto; a imagem só é redimensionada verticalmente para
# preencher a altura-alvo. Não comprime o espaçamento horizontal entre letras.
DEFAULT_FILL_RECTANGLE = True
DEFAULT_FILL_RECTANGLE_LINE_HEIGHT_RATIO = 1.20  # line_height ≈ font_size * 1.20
DEFAULT_FILL_RECTANGLE_WIDTH_TOLERANCE = 0.30    # aceita natural até 130% do bbox_w
DEFAULT_FILL_RECTANGLE_RENDER_SCALE = 2          # renderiza a 2x para melhor qualidade no upscale
DEFAULT_TEXT_BACKGROUND_BLUR_RADIUS = 12
DEFAULT_TEXT_BLUR_MASK_FEATHER = 3
FILL_RECTANGLE_WIDTH_OVERFLOW = 0.05             # tolerância para arredondamento/contorno

# Candidatos a fonte pesada, em ordem de preferência. Inclui variantes
# Windows (Arial Black, Arial Bold) e equivalentes Linux para testes locais.
HEAVY_FONT_CANDIDATES = [
    "C:/Windows/Fonts/ariblk.ttf",      # Arial Black
    "C:/Windows/Fonts/ARIBLK.TTF",
    "C:/Windows/Fonts/arblk.ttf",
    "C:/Windows/Fonts/arialbd.ttf",     # Arial Bold
    "C:/Windows/Fonts/ARIALBD.TTF",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-ExtraLight.ttf",
]


# ---------------------------------------------------------------------------
# Erros
# ---------------------------------------------------------------------------
class SubstitutionError(RuntimeError):
    """Erro recuperável do módulo de substituição."""


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------
@dataclass
class OCRSegment:
    """Segmento de texto consolidado pelo analisar_video.py."""
    text: str
    bbox: tuple[int, int, int, int] | None
    first_seen_seconds: float
    last_seen_seconds: float
    appearances: int
    normalized_text: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class Substitution:
    original: str
    replacement: str
    function: str
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class RenderedLine:
    """Linha de texto já medida e posicionada."""
    text: str
    font: ImageFont.FreeTypeFont
    font_size: int
    color: str
    stroke: int
    stroke_color: str
    bbox: tuple[int, int, int, int]   # inclui contorno (textbbox com stroke_width)
    x: int
    y: int
    shadow: bool = False
    shadow_color: str = "#000000"
    shadow_offset: int = 0
    # Quando preenchida, a linha já vem como imagem renderizada (possivelmente
    # esticada para preencher o retângulo do bbox). draw_overlay cola essa
    # imagem em vez de chamar draw.text.
    rendered_image: Any = None  # PIL.Image.Image | None

    @property
    def width(self) -> int:
        return self.bbox[2] - self.bbox[0]

    @property
    def height(self) -> int:
        return self.bbox[3] - self.bbox[1]


@dataclass
class OverlayItem:
    segment: OCRSegment
    substitution: Substitution
    bbox: tuple[int, int, int, int]
    lines: list[RenderedLine]


# ---------------------------------------------------------------------------
# Carregamento dos JSON
# ---------------------------------------------------------------------------
def load_json(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise SubstitutionError(
            f"Não encontrei o {label}: {path}\n"
            f"Rode primeiro o analisar_video.py e o testar_textos_qwen.py para gerá-lo."
        )
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SubstitutionError(f"{label} inválido ({path}): {exc}") from exc


def extract_segments(ocr_report: dict[str, Any]) -> list[OCRSegment]:
    """Converte text_segments do relatório OCR em OCRSegment."""
    raw_segments = ocr_report.get("text_segments") or []
    if not raw_segments:
        raise SubstitutionError(
            "O relatório OCR não contém 'text_segments'. "
            "Verifique se o analisar_video.py foi executado até o fim."
        )

    segments: list[OCRSegment] = []
    for raw in raw_segments:
        text = (raw.get("text") or "").strip()
        if not text:
            continue
        bbox = _parse_bbox(raw.get("bbox"))
        segments.append(OCRSegment(
            text=text,
            bbox=bbox,
            first_seen_seconds=float(raw.get("first_seen_seconds", 0.0)),
            last_seen_seconds=float(raw.get("last_observed_seconds", raw.get("last_seen_seconds", 0.0))),
            appearances=int(raw.get("appearances", 0)),
            normalized_text=normalize_text_for_match(text),
            raw=raw,
        ))
    return segments


def _parse_bbox(value: Any) -> tuple[int, int, int, int] | None:
    if value is None:
        return None
    try:
        nums = [int(round(float(v))) for v in value]
    except (TypeError, ValueError):
        return None
    if len(nums) != 4:
        return None
    x1, y1, x2, y2 = nums
    if x2 < x1:
        x1, x2 = x2, x1
    if y2 < y1:
        y1, y2 = y2, y1
    return (x1, y1, x2, y2)


def extract_substitutions(substitutions_data: dict[str, Any]) -> list[Substitution]:
    items = substitutions_data.get("substituicoes") or substitutions_data.get("substituições") or []
    if not isinstance(items, list):
        raise SubstitutionError(
            "substituicao_textos.json não contém a lista 'substituicoes'."
        )

    result: list[Substitution] = []
    for raw in items:
        original = (raw.get("texto_original") or "").strip()
        replacement = (raw.get("melhor_alternativa") or "").strip()
        if not original or not replacement:
            continue
        result.append(Substitution(
            original=original,
            replacement=replacement,
            function=str(raw.get("funcao", "")).strip(),
            raw=raw,
        ))
    return result


# ---------------------------------------------------------------------------
# Associação OCR ↔ Qwen
# ---------------------------------------------------------------------------
def normalize_text_for_match(text: str) -> str:
    """Normaliza texto para comparação: minúsculas, sem acentos, sem espaços extras."""
    value = re.sub(r"\s+", " ", text).strip().casefold()
    # Remove acentos para casar variações de OCR ("precissa" vs "precisa")
    value = re.sub(r"[àáâãä]", "a", value)
    value = re.sub(r"[èéêë]", "e", value)
    value = re.sub(r"[ìíîï]", "i", value)
    value = re.sub(r"[òóôõö]", "o", value)
    value = re.sub(r"[ùúûü]", "u", value)
    value = re.sub(r"[ç]", "c", value)
    value = re.sub(r"[ñ]", "n", value)
    # Tira pontuação final solta
    value = value.rstrip(".…!?,:;-")
    return value.strip()


def match_segments_to_substitutions(
    segments: list[OCRSegment],
    substitutions: list[Substitution],
) -> list[tuple[OCRSegment, Substitution]]:
    """Associa cada segmento OCR a uma substituição do Qwen.

    Estratégia:
    1. Correspondência exata (texto normalizado idêntico).
    2. Correspondência por substring (um contém o outro).
    3. Correspondência fuzzy por token-set ratio (>= 75%).

    Qualquer substituição sem par OCR gera erro explícito, pois indica
    divergência entre o que o Qwen recebeu e o que está no relatório.
    """
    matched_segments: list[tuple[OCRSegment, Substitution]] = []
    used_subs: set[int] = set()

    # Passo 1: exato
    norm_to_seg = {seg.normalized_text: seg for seg in segments}
    for i, sub in enumerate(substitutions):
        norm = normalize_text_for_match(sub.original)
        if norm in norm_to_seg and i not in used_subs:
            matched_segments.append((norm_to_seg[norm], sub))
            used_subs.add(i)

    # Passo 2: substring
    remaining_subs = [(i, s) for i, s in enumerate(substitutions) if i not in used_subs]
    remaining_segs = [s for s in segments if s not in [m[0] for m in matched_segments]]

    for i, sub in list(remaining_subs):
        norm_sub = normalize_text_for_match(sub.original)
        for seg in list(remaining_segs):
            if not seg.bbox:
                continue
            if norm_sub in seg.normalized_text or seg.normalized_text in norm_sub:
                matched_segments.append((seg, sub))
                used_subs.add(i)
                remaining_segs.remove(seg)
                remaining_subs = [(j, s) for j, s in remaining_subs if j != i]
                break

    # Passo 3: fuzzy
    for i, sub in list(remaining_subs):
        norm_sub = normalize_text_for_match(sub.original)
        best_seg = None
        best_score = 0.0
        for seg in remaining_segs:
            score = _token_set_ratio(norm_sub, seg.normalized_text)
            if score > best_score:
                best_score = score
                best_seg = seg
        if best_seg is not None and best_score >= 0.75:
            matched_segments.append((best_seg, sub))
            used_subs.add(i)
            remaining_segs.remove(best_seg)
            remaining_subs = [(j, s) for j, s in remaining_subs if j != i]

    # Erro explícito se sobrou substituição sem segmento
    if remaining_subs:
        missing = "\n".join(f"  - {sub.original!r}" for _, sub in remaining_subs)
        raise SubstitutionError(
            "Substituições do Qwen sem correspondência no OCR:\n" + missing +
            "\nRode novamente o testar_textos_qwen.py com o relatório OCR atualizado."
        )

    return matched_segments


def _token_set_ratio(a: str, b: str) -> float:
    """Token-set ratio simplificado (similar ao fuzzywuzzy) sem dependência externa."""
    if not a or not b:
        return 0.0
    tokens_a = set(a.split())
    tokens_b = set(b.split())
    if not tokens_a or not tokens_b:
        return 0.0
    intersection = tokens_a & tokens_b
    union = tokens_a | tokens_b
    return len(intersection) / len(union)


# ---------------------------------------------------------------------------
# Fontes
# ---------------------------------------------------------------------------
def find_heavy_font(size: int) -> ImageFont.FreeTypeFont:
    """Localiza uma fonte pesada disponível no sistema."""
    for candidate in HEAVY_FONT_CANDIDATES:
        path = Path(candidate)
        if path.is_file():
            return ImageFont.truetype(str(path), size)
    # Último recurso: fonte default do PIL (sem TrueType). Aviso será dado no main.
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def font_family_name(font: ImageFont.FreeTypeFont) -> str:
    try:
        return font.getname()[0]
    except Exception:
        return "default"


# ---------------------------------------------------------------------------
# Splitting de linhas
# ---------------------------------------------------------------------------
def split_text_candidates(text: str, max_lines: int) -> list[list[str]]:
    """Gera candidatos de quebra do texto em 1..max_lines linhas."""
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []
    words = text.split(" ")
    if len(words) == 1:
        return [[words[0]]]

    candidates: list[list[str]] = []
    # 1 linha
    candidates.append([text])

    # 2..max_lines linhas
    for n in range(2, max_lines + 1):
        if len(words) < n:
            break
        # Divide em n partes o mais balanceado possível por palavra
        # mas também testa divisões enviesando para a última linha maior.
        for split_positions in _iter_split_positions(len(words), n):
            lines = _build_lines_from_splits(words, split_positions)
            if lines and not any(not ln.strip() for ln in lines):
                candidates.append(lines)
    return candidates


def _iter_split_positions(n_words: int, n_lines: int) -> Iterable[tuple[int, ...]]:
    """Gera posições de corte (índices onde uma linha termina e a próxima começa)."""
    if n_lines < 2 or n_words < n_lines:
        return
    # Distribui palavras tentando deixar a última linha com mais palavras
    # que a primeira (para a última virar a âncora), conforme exemplo da spec.
    for first_len in range(1, n_words - (n_lines - 2)):
        if n_lines == 2:
            yield (first_len,)
        else:
            remaining = n_words - first_len
            for sub in _iter_split_positions(remaining, n_lines - 1):
                yield (first_len,) + tuple(first_len + x for x in sub)


def _build_lines_from_splits(words: list[str], splits: tuple[int, ...]) -> list[str]:
    bounds = [0, *splits, len(words)]
    return [" ".join(words[bounds[i]:bounds[i + 1]]) for i in range(len(bounds) - 1)]


# ---------------------------------------------------------------------------
# Medição e layout das linhas
# ---------------------------------------------------------------------------
def measure_line(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    stroke: int,
) -> tuple[int, int, int, int]:
    """Retorna textbbox (com stroke) de uma linha."""
    return draw.textbbox((0, 0), text, font=font, stroke_width=stroke)


def pick_font_for_line(
    draw: ImageDraw.ImageDraw,
    text: str,
    target_width: int,
    stroke: int,
    *,
    max_font: int,
    min_font: int,
) -> tuple[ImageFont.FreeTypeFont | None, tuple[int, int, int, int] | None, int]:
    """Encontra o maior tamanho de fonte tal que a linha caiba em target_width."""
    best_size = None
    best_font = None
    best_bbox = None
    for size in range(max_font, min_font - 1, -1):
        font = find_heavy_font(size)
        bbox = measure_line(draw, text, font, stroke)
        if (bbox[2] - bbox[0]) <= target_width:
            best_size = size
            best_font = font
            best_bbox = bbox
            break
    return best_font, best_bbox, best_size


def compute_stroke_for_size(font_size: int, stroke_ratio: float) -> int:
    return max(4, int(round(font_size * stroke_ratio)))


# ---------------------------------------------------------------------------
# Modo preencher retângulo (fill_rectangle)
# ---------------------------------------------------------------------------
def _render_line_image(
    text: str,
    font: ImageFont.FreeTypeFont,
    stroke: int,
    fill_color: str,
    stroke_color: str,
    *,
    render_scale: int,
) -> tuple[Image.Image, tuple[int, int, int, int]]:
    """Renderiza uma linha (com contorno) em imagem RGBA transparente.

    Renderiza em resolução amplificada (render_scale) para manter qualidade
    quando a imagem for esticada para preencher o retângulo.
    Retorna (imagem, bbox_da_imagem_em_coordenadas_naturais).
    """
    # Mede em resolução natural.
    measure_draw = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    natural_bbox = measure_draw.textbbox((0, 0), text, font=font, stroke_width=stroke)
    nat_w = natural_bbox[2] - natural_bbox[0]
    nat_h = natural_bbox[3] - natural_bbox[1]

    # Renderiza em resolução amplificada para suavizar o upscale.
    scaled_font = find_heavy_font(max(8, int(round(font.size * render_scale))))
    scaled_stroke = max(1, int(round(stroke * render_scale)))
    scaled_measure = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    scaled_bbox = scaled_measure.textbbox((0, 0), text, font=scaled_font, stroke_width=scaled_stroke)
    sc_w = scaled_bbox[2] - scaled_bbox[0]
    sc_h = scaled_bbox[3] - scaled_bbox[1]

    pad = scaled_stroke + 4
    temp = Image.new("RGBA", (sc_w + 2 * pad, sc_h + 2 * pad), (0, 0, 0, 0))
    temp_draw = ImageDraw.Draw(temp)
    temp_draw.text(
        (pad - scaled_bbox[0], pad - scaled_bbox[1]),
        text,
        font=scaled_font,
        fill=fill_color,
        stroke_width=scaled_stroke,
        stroke_fill=stroke_color,
    )

    # Crop ao conteúdo real (remove borda transparente excessiva).
    content = temp.getbbox()
    if content:
        temp = temp.crop(content)

    return temp, natural_bbox


def _render_line_with_tracking(
    text: str,
    font: ImageFont.FreeTypeFont,
    stroke: int,
    fill_color: str,
    stroke_color: str,
    target_width: int,
    *,
    render_scale: int,
    max_expand_ratio: float = 0.40,
) -> tuple[Image.Image, tuple[int, int, int, int], float]:
    """Renderiza uma linha ajustando o espaçamento entre caracteres para atingir
    target_width sem condensar o texto.

    - Se natural_width < target_width: adiciona tracking positivo, limitado
      a max_expand_ratio * font_size por gap.
    - Retorna o fator de largura residual sem redimensionar a imagem.
    - Retorna (imagem, bbox_natural, stretch_factor_horizontal) onde stretch_factor
      é o quanto ainda precisa esticar a imagem horizontalmente após o tracking
      (1.0 = nenhuma distorção residual).
    """
    measure_draw = ImageDraw.Draw(Image.new("RGBA", (1, 1)))

    # Bbox natural com stroke (o que será desenhado).
    natural_bbox = measure_draw.textbbox((0, 0), text, font=font, stroke_width=stroke)

    # Renderiza em resolução amplificada.
    scaled_font = find_heavy_font(max(8, int(round(font.size * render_scale))))
    scaled_stroke = max(1, int(round(stroke * render_scale)))
    target_w_scaled = target_width * render_scale

    # Usa a largura desenhada da linha inteira para decidir se cabe. Se ela já
    # excede o alvo, desenha a linha inteira sem tracking negativo: apertar os
    # avanços individuais pode sobrepor letras, especialmente em fontes pesadas.
    scaled_bbox = measure_draw.textbbox(
        (0, 0), text, font=scaled_font, stroke_width=scaled_stroke
    )
    sc_h = scaled_bbox[3] - scaled_bbox[1]
    char_widths_scaled = [measure_draw.textlength(c, font=scaled_font) for c in text]
    natural_w_scaled = sum(char_widths_scaled)
    natural_w_scaled_with_stroke = natural_w_scaled + 2 * scaled_stroke
    if (
        scaled_bbox[2] - scaled_bbox[0] >= target_w_scaled
        or natural_w_scaled_with_stroke >= target_w_scaled
    ):
        image, natural_bbox = _render_line_image(
            text, font, stroke, fill_color, stroke_color,
            render_scale=render_scale,
        )
        actual_w_natural = image.size[0] / render_scale
        return image, natural_bbox, target_width / max(1, actual_w_natural)

    # Positive tracking uses per-character advances because the characters are
    # drawn separately in this branch.
    n_chars = len(text)
    n_gaps = n_chars - 1

    if n_gaps <= 0:
        extra_per_gap = 0.0
    else:
        diff = target_w_scaled - natural_w_scaled_with_stroke
        max_expand = scaled_font.size * max_expand_ratio
        extra_per_gap = min(max_expand, max(0.0, diff / n_gaps))

    # Largura final esperada com tracking.
    final_w_scaled = natural_w_scaled_with_stroke + extra_per_gap * n_gaps
    pad = scaled_stroke + 4
    temp_w = int(final_w_scaled + 2 * pad + 4)
    temp_h = int(sc_h + 2 * pad)
    temp = Image.new("RGBA", (temp_w, temp_h), (0, 0, 0, 0))
    temp_draw = ImageDraw.Draw(temp)

    # Desenha caractere por caractere com tracking.
    # textlength sem stroke_width para avance natural do char.
    x = pad - scaled_bbox[0]
    y = pad - scaled_bbox[1]
    for i, char in enumerate(text):
        if i > 0:
            x += extra_per_gap
        temp_draw.text(
            (x, y), char, font=scaled_font,
            fill=fill_color, stroke_width=scaled_stroke, stroke_fill=stroke_color,
        )
        x += temp_draw.textlength(char, font=scaled_font)

    # Crop ao conteúdo.
    content = temp.getbbox()
    if content:
        temp = temp.crop(content)

    # Calcula stretch horizontal residual (quanto ainda falta para atingir target_width).
    # temp está em resolução escalada; converte para resolução natural para comparar.
    actual_w_natural = temp.size[0] / render_scale
    residual_stretch = target_width / max(1, actual_w_natural)

    return temp, natural_bbox, residual_stretch


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _make_shadow_silhouette(img: Image.Image, shadow_color: str) -> Image.Image:
    """Cria uma silhueta sólida da imagem na cor da sombra, mantendo o alpha."""
    if img.mode != "RGBA":
        img = img.convert("RGBA")
    _, _, _, alpha = img.split()
    rgb = _hex_to_rgb(shadow_color)
    shadow = Image.new("RGBA", img.size, (*rgb, 0))
    shadow.putalpha(alpha)
    return shadow


def layout_fill_rectangle(
    item_bbox: tuple[int, int, int, int],
    replacement_text: str,
    *,
    video_size: tuple[int, int],
    max_font: int,
    min_font: int,
    readable_font: int,
    max_lines: int,
    spacing_px: int,
    line_colors: Sequence[str],
    stroke_color: str,
    stroke_ratio: float,
    shadow: bool,
    shadow_color: str,
    shadow_offset_ratio: float,
    line_height_ratio: float = DEFAULT_FILL_RECTANGLE_LINE_HEIGHT_RATIO,
    width_tolerance: float = DEFAULT_FILL_RECTANGLE_WIDTH_TOLERANCE,
    render_scale: int = DEFAULT_FILL_RECTANGLE_RENDER_SCALE,
) -> list[RenderedLine]:
    """Preenche o retângulo do bbox com o texto substituto.

    Estratégia:
    - Tenta 1, 2 e 3 linhas. Para cada N, calcula a fonte pela altura e reduz
      seu tamanho até a largura real das linhas caber no bbox (com pequena
      tolerância para contorno e arredondamento).
    - Escolhe o N cuja largura natural média mais se aproxima de bbox_w
      (menor distorção horizontal ao esticar).
    - Renderiza cada linha em resolução amplificada (render_scale) e estica
      a imagem resultante para EXATAMENTE (bbox_w, bbox_h/N - spacing),
      preenchendo o retângulo por completo.
    - Posiciona as linhas do topo ao fundo do bbox.
    - Aceita distorção proporcional das letras (esticar/alargar), conforme
      solicitação explícita do usuário.
    """
    x1, y1, x2, y2 = item_bbox
    bbox_w = x2 - x1
    bbox_h = y2 - y1
    cx = (x1 + x2) / 2

    if bbox_w <= 0 or bbox_h <= 0:
        raise SubstitutionError(f"bbox inválido (zero ou negativo): {item_bbox}")

    measure_draw = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    candidates = split_text_candidates(replacement_text, max_lines)
    if not candidates:
        raise SubstitutionError(f"Texto substituto vazio para bbox {item_bbox}.")

    # Avalia cada candidato (N linhas), reduzindo a fonte quando a largura
    # natural ultrapassa o bbox. Um pequeno overflow evita reduzir um pixel
    # extra por causa de arredondamento e das métricas do contorno.
    best: tuple[tuple[float, int], list[str], int, int] | None = None
    for lines_text in candidates:
        n = len(lines_text)
        target_h_per_line = (bbox_h - (n - 1) * spacing_px) / n
        if target_h_per_line <= 0:
            continue
        height_based_size = max(
            min_font, min(max_font, int(target_h_per_line / line_height_ratio))
        )
        max_width = bbox_w * (1 + FILL_RECTANGLE_WIDTH_OVERFLOW)
        size = height_based_size
        while size > min_font:
            stroke = compute_stroke_for_size(size, stroke_ratio)
            font = find_heavy_font(size)
            widths = [
                measure_line(measure_draw, text, font, stroke)[2]
                - measure_line(measure_draw, text, font, stroke)[0]
                for text in lines_text
            ]
            if max(widths, default=0) <= max_width:
                break
            size -= 1

        stroke = compute_stroke_for_size(size, stroke_ratio)
        font = find_heavy_font(size)
        widths = [
            measure_line(measure_draw, text, font, stroke)[2]
            - measure_line(measure_draw, text, font, stroke)[0]
            for text in lines_text
        ]

        # Rejeita se alguma linha for muito mais larga que o bbox (não dá para
        # condensar sem distorção extrema).
        max_natural = max(widths) if widths else 0
        if max_natural > bbox_w * (1 + width_tolerance):
            continue

        # Penaliza distorção horizontal e a redução da fonte em relação à
        # altura-alvo, para não escolher uma única linha excessivamente baixa.
        distortions = [abs(bbox_w / max(1, w) - 1.0) for w in widths]
        avg_distortion = (
            sum(distortions) / len(distortions)
            + (height_based_size - size) / height_based_size
        )
        # Desempate: prefere menos linhas.
        score = (-avg_distortion, -n)
        if best is None or score > best[0]:
            best = (score, lines_text, size, stroke)

    if best is None:
        # Fallback: primeira candidata, fonte mínima razoável.
        lines_text = candidates[0]
        n = len(lines_text)
        target_h_per_line = (bbox_h - (n - 1) * spacing_px) / n
        size = max(min_font, min(max_font, int(target_h_per_line / line_height_ratio)))
        stroke = compute_stroke_for_size(size, stroke_ratio)
        best = ((0.0, -n), lines_text, size, stroke)

    (_, _), lines_text, size, stroke = best
    n = len(lines_text)
    target_h_per_line = (bbox_h - (n - 1) * spacing_px) / n
    target_w = bbox_w

    print(
        f"[FillRect] bbox {item_bbox} ({bbox_w}x{bbox_h}px), "
        f"{n} linha(s), fonte base {size}px, stroke {stroke}px, "
        f"alvo por linha {target_w:.0f}x{target_h_per_line:.0f}px"
    )

    # Renderiza cada linha com tracking positivo quando há espaço. Nunca
    # condensa os avanços entre caracteres; textos largos já tiveram a fonte
    # reduzida acima e podem exceder ligeiramente o bbox.
    # A altura é ajustada via resize vertical (distorção vertical é menos
    # perceptível que distorção horizontal).
    # IMPORTANTE: quando há tracking positivo, o contorno é espessado para que
    # os traços de caracteres adjacentes se sobreponham e tapem as frestas
    # onde o texto antigo poderia aparecer.
    out: list[RenderedLine] = []
    current_y = float(y1)
    for i, text in enumerate(lines_text):
        color = line_colors[i % len(line_colors)]
        font = find_heavy_font(size)
        # Mede tracking projetado para escolher stroke que cubra as frestas.
        measure_draw_temp = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
        natural_w_for_tracking = measure_draw_temp.textlength(text, font=font) + 2 * stroke
        n_gaps = max(1, len(text) - 1)
        projected_tracking = max(0, (target_w - natural_w_for_tracking) / n_gaps)
        # Stroke boosted: cobre o tracking + margem para frestas não ficarem vazias.
        # Se tracking = 0, usa stroke normal. Se tracking > 0, stroke >= tracking.
        boosted_stroke = max(stroke, int(round(projected_tracking * 1.1)) + 2)
        # Limita o boost para não ficar grotesco (max 35% do font_size).
        boosted_stroke = min(boosted_stroke, int(round(size * 0.35)))
        # Renderiza com tracking para atingir target_w sem distorcer letras.
        line_img, natural_bbox, residual_h_stretch = _render_line_with_tracking(
            text, font, boosted_stroke, color, stroke_color,
            target_width=target_w,
            render_scale=render_scale,
        )
        # Altura-alvo desta linha (resize vertical é seguro: não causa overlap
        # de caracteres, apenas estica/condensa a altura das letras).
        th = max(1, int(round(target_h_per_line)))
        # LARGURA: NÃO faz resize horizontal. Usa a largura natural da imagem
        # renderizada com tracking. A imagem vem em resolução escalada (2x),
        # então converte para resolução natural antes de usar.
        actual_w_scaled = line_img.size[0]
        actual_h_scaled = line_img.size[1]
        # Reduz para resolução natural (divide por render_scale) usando LANCZOS.
        natural_w = max(1, actual_w_scaled // render_scale)
        natural_h = max(1, actual_h_scaled // render_scale)
        line_img_natural = line_img.resize((natural_w, natural_h), Image.LANCZOS)
        tw = natural_w
        # Resize SÓ vertical: mantém largura natural, ajusta altura para th.
        if natural_h != th:
            stretched = line_img_natural.resize((tw, th), Image.LANCZOS)
        else:
            stretched = line_img_natural

        # Centraliza no bbox quando possível e mantém a linha inteira no frame.
        max_x = max(0, video_size[0] - tw)
        x = min(max(int(round(cx - tw / 2)), 0), max_x)
        # Se a imagem extravasar o bbox (tw > target_w), ainda centraliza em cx.
        y = int(round(current_y))

        # Sombra SÓ quando necessária: tracking > 3px (há frestas a tapar) OU
        # múltiplas linhas (pode haver gaps verticais). Para texto simples sem
        # tracking, a sombra cria ghosting (parece texto duplicado).
        needs_shadow = shadow and (projected_tracking > 3.0 or len(lines_text) > 1)
        use_shadow = needs_shadow
        sh_offset = max(1, int(round(boosted_stroke * shadow_offset_ratio))) if use_shadow else 0

        nat_w = natural_bbox[2] - natural_bbox[0]
        nat_h = natural_bbox[3] - natural_bbox[1]
        overflow = tw - target_w
        print(
            f"  Linha {i+1}: {text!r} | fonte base {size}px | "
            f"natural {nat_w}x{nat_h}px | tracking projetado {projected_tracking:.1f}px/gap | "
            f"stroke {stroke}px -> {boosted_stroke}px | "
            f"largura final {tw}px (bbox {int(target_w)}px"
            + (f", extravasa {overflow}px" if overflow > 0 else ", dentro") + ") | "
            f"altura {th}px | cor {color}"
            + (f" | sombra offset {sh_offset}px" if use_shadow else " | sem sombra")
        )

        out.append(RenderedLine(
            text=text,
            font=font,
            font_size=size,
            color=color,
            stroke=boosted_stroke,
            stroke_color=stroke_color,
            bbox=(x, y, x + tw, y + th),
            x=x,
            y=y,
            shadow=use_shadow,
            shadow_color=shadow_color,
            shadow_offset=sh_offset,
            rendered_image=stretched,
        ))
        current_y += target_h_per_line + spacing_px

    return out


def layout_overlay_item(
    item_bbox: tuple[int, int, int, int],
    replacement_text: str,
    *,
    video_size: tuple[int, int],
    max_font: int,
    min_font: int,
    readable_font: int,
    width_ratio: float,
    max_lines: int,
    spacing_px: int,
    line_colors: Sequence[str],
    stroke_color: str,
    stroke_ratio: float,
    vertical_fill: bool = True,
    vertical_fill_tolerance: float = DEFAULT_VERTICAL_FILL_TOLERANCE,
    vertical_fill_width_overflow: float = DEFAULT_VERTICAL_FILL_WIDTH_OVERFLOW,
    vertical_stroke_boost: float = DEFAULT_VERTICAL_STROKE_BOOST,
    shadow: bool = True,
    shadow_color: str = DEFAULT_SHADOW_COLOR,
    shadow_offset_ratio: float = DEFAULT_SHADOW_OFFSET_RATIO,
) -> list[RenderedLine]:
    """Calcula as linhas para um item, sem sobreposição vertical.

    Estratégia:
    - Avalia candidatas com 1, 2 e 3 linhas (nesta ordem de preferência).
    - Para cada quantidade de linhas, escolhe a divisão que maximiza a largura
      da linha mais comprida (melhor cobertura horizontal do texto antigo).
    - Usa a configuração com MENOS linhas cuja menor fonte seja >= readable_font.
    - Se nenhuma atender, cai para a que tiver a maior menor-fonte.
    - A linha mais comprida é ancorada no centro vertical do bbox original.
    - Linhas anteriores à âncora (em ordem de leitura) são empilhadas acima.
    - Linhas posteriores são empilhadas abaixo.
    - Espaçamento vertical usa métrica real (bbox com stroke) + spacing_px,
      com folga mínima proporcional ao contorno médio.
    - Modo preenchimento vertical: quando o bloco novo é mais baixo que o
      bbox do texto antigo, amplia a fonte (até max_font ou limite de largura),
      distribui as linhas pela altura do bbox, engrossa o contorno e ativa
      sombra para cobrir o retângulo do texto antigo.
    """
    x1, y1, x2, y2 = item_bbox
    area_w = x2 - x1
    area_h = y2 - y1
    cx = (x1 + x2) / 2
    cy = (y1 + y2) / 2

    # Imagem temporária só para obter um ImageDraw válido.
    tmp = Image.new("RGBA", (1, 1))
    draw = ImageDraw.Draw(tmp)

    candidates = split_text_candidates(replacement_text, max_lines)
    if not candidates:
        raise SubstitutionError(f"Texto substituto vazio para bbox {item_bbox}.")

    target_width = max(1, int(area_w * width_ratio))

    def evaluate(lines_text: list[str]) -> tuple[list | None, int, int]:
        """Retorna (rendered, min_size, longest_width) ou (None, 0, 0)."""
        rendered: list[tuple[str, ImageFont.FreeTypeFont, int, tuple[int, int, int, int], int]] = []
        for text in lines_text:
            estimated_stroke = compute_stroke_for_size((max_font + min_font) // 2, stroke_ratio)
            font, bbox, size = pick_font_for_line(
                draw, text, target_width, estimated_stroke,
                max_font=max_font, min_font=min_font,
            )
            if font is None:
                return None, 0, 0
            # Refina stroke para o tamanho real escolhido.
            stroke = compute_stroke_for_size(size, stroke_ratio)
            bbox = measure_line(draw, text, font, stroke)
            while (bbox[2] - bbox[0]) > target_width and stroke > 4:
                stroke -= 1
                bbox = measure_line(draw, text, font, stroke)
            if (bbox[2] - bbox[0]) > target_width:
                return None, 0, 0
            rendered.append((text, font, size, bbox, stroke))
        min_size = min(r[2] for r in rendered)
        longest_width = max(r[3][2] - r[3][0] for r in rendered)
        return rendered, min_size, longest_width

    # Agrupa candidatas por número de linhas.
    by_n: dict[int, list[list[str]]] = {}
    for lines_text in candidates:
        by_n.setdefault(len(lines_text), []).append(lines_text)

    # Para cada n, escolhe a divisão com maior (min_size, longest_width).
    # Maximizar min_size favorece divisões em que a linha mais comprida é
    # relativamente curta (cabe em fonte grande), garantindo boa legibilidade
    # E boa cobertura da largura do bbox pela linha mais comprida.
    best_per_n: dict[int, tuple[list[str], list, int, int]] = {}
    for n, group in by_n.items():
        best = None
        for lines_text in group:
            # Rejeita divisões com linha muito curta: alguma linha com menos
            # de 25% dos caracteres totais torna a divisão visualmente pobre.
            total_chars = sum(len(t) for t in lines_text)
            if total_chars == 0:
                continue
            if any(len(t) < total_chars * 0.20 for t in lines_text):
                # Exceção: se a própria substituição é curta, permite.
                if total_chars > 12:
                    continue
            rendered, min_size, longest_width = evaluate(lines_text)
            if rendered is None:
                continue
            key = (min_size, longest_width)
            if best is None or key > best[2:]:
                best = (lines_text, rendered, min_size, longest_width)
        if best is not None:
            best_per_n[n] = best

    if not best_per_n:
        # Último recurso: min_font forçado na primeira candidata.
        lines_text = candidates[0]
        stroke = compute_stroke_for_size(min_font, stroke_ratio)
        rendered = []
        for text in lines_text:
            font = find_heavy_font(min_font)
            bbox = measure_line(draw, text, font, stroke)
            rendered.append((text, font, min_font, bbox, stroke))
        best_per_n[len(lines_text)] = (lines_text, rendered, min_font, 0)

    # Seleção: preferir menos linhas, desde que min_size >= readable_font.
    chosen = None
    for n in sorted(best_per_n.keys()):
        lines_text, rendered, min_size, longest_width = best_per_n[n]
        if min_size >= readable_font:
            chosen = best_per_n[n]
            break
    if chosen is None:
        # Nenhuma atinge readable_font: escolhe a de maior min_size.
        chosen = max(best_per_n.values(), key=lambda item: (item[2], -len(item[0])))

    lines_text, rendered, _, _ = chosen
    pre: list[tuple[str, ImageFont.FreeTypeFont, int, tuple[int, int, int, int], int]] = rendered

    # Índice da linha mais comprida (âncora).
    widths = [r[3][2] - r[3][0] for r in pre]
    anchor_idx = max(range(len(widths)), key=lambda i: widths[i])

    anchor_bbox = pre[anchor_idx][3]
    anchor_w = anchor_bbox[2] - anchor_bbox[0]
    anchor_h = anchor_bbox[3] - anchor_bbox[1]

    # Espaçamento dinâmico: max(spacing_px, 60% do stroke médio) para garantir folga.
    avg_stroke = sum(r[4] for r in pre) / len(pre)
    dynamic_spacing = max(spacing_px, int(round(avg_stroke * 0.6)))

    # Calcula altura total do bloco (linhas + espaçamentos).
    total_height = sum(r[3][3] - r[3][1] for r in pre) + dynamic_spacing * (len(pre) - 1)

    # ------------------------------------------------------------------
    # MODO PREENCHIMENTO VERTICAL
    # Quando o bloco novo é mais baixo que o bbox do texto antigo (típico
    # quando o texto novo tem menos linhas que o antigo), amplia a fonte
    # até preencher a altura do retângulo antigo, respeitando max_font e
    # permitindo leve extravasamento horizontal (vertical_fill_width_overflow).
    # Se mesmo no max_font o bloco ainda for mais baixo, engrossa o contorno
    # (vertical_stroke_boost) e ativa sombra para cobertura visual extra.
    # ------------------------------------------------------------------
    fill_applied = False
    fill_log: list[str] = []
    if vertical_fill and total_height < area_h * vertical_fill_tolerance:
        # Calcula fator de escala para preencher a altura do bbox.
        target_block_height = area_h
        scale_factor = target_block_height / max(1, total_height)

        # Amplia fontes (capped em max_font) e re-mede.
        boosted_pre: list[tuple[str, ImageFont.FreeTypeFont, int, tuple[int, int, int, int], int]] = []
        max_allowed_width = int(area_w * vertical_fill_width_overflow)
        for text, _old_font, old_size, _old_bbox, _old_stroke in pre:
            new_size = min(int(round(old_size * scale_factor)), max_font)
            new_font = find_heavy_font(new_size)
            new_stroke = compute_stroke_for_size(new_size, stroke_ratio)
            new_bbox = measure_line(draw, text, new_font, new_stroke)
            # Se a linha ficou mais larga que o limite, reduz fonte até caber.
            while (new_bbox[2] - new_bbox[0]) > max_allowed_width and new_size > old_size:
                new_size -= 1
                new_font = find_heavy_font(new_size)
                new_stroke = compute_stroke_for_size(new_size, stroke_ratio)
                new_bbox = measure_line(draw, text, new_font, new_stroke)
            boosted_pre.append((text, new_font, new_size, new_bbox, new_stroke))
            fill_log.append(
                f"  VFill: '{text[:30]}' fonte {old_size}px -> {new_size}px, "
                f"altura {new_bbox[3]-new_bbox[1]}px"
            )
        pre = boosted_pre

        # Recomputa âncora e altura total após boost.
        widths = [r[3][2] - r[3][0] for r in pre]
        anchor_idx = max(range(len(widths)), key=lambda i: widths[i])
        anchor_bbox = pre[anchor_idx][3]
        anchor_w = anchor_bbox[2] - anchor_bbox[0]
        anchor_h = anchor_bbox[3] - anchor_bbox[1]
        avg_stroke = sum(r[4] for r in pre) / len(pre)
        dynamic_spacing = max(spacing_px, int(round(avg_stroke * 0.6)))
        total_height = sum(r[3][3] - r[3][1] for r in pre) + dynamic_spacing * (len(pre) - 1)

        # Se ainda ficou abaixo da tolerância, engrossa contorno e ativa sombra.
        if total_height < area_h * vertical_fill_tolerance:
            boosted_pre2 = []
            for text, font, size, _bbox, _stroke in pre:
                boosted_stroke = max(_stroke, int(round(_stroke * vertical_stroke_boost)))
                boosted_stroke = max(boosted_stroke, int(round(size * stroke_ratio * 1.4)))
                new_bbox = measure_line(draw, text, font, boosted_stroke)
                boosted_pre2.append((text, font, size, new_bbox, boosted_stroke))
                fill_log.append(
                    f"  VFill stroke boost: '{text[:30]}' stroke {_stroke}px -> {boosted_stroke}px"
                )
            pre = boosted_pre2
            widths = [r[3][2] - r[3][0] for r in pre]
            anchor_idx = max(range(len(widths)), key=lambda i: widths[i])
            anchor_bbox = pre[anchor_idx][3]
            anchor_w = anchor_bbox[2] - anchor_bbox[0]
            anchor_h = anchor_bbox[3] - anchor_bbox[1]
            avg_stroke = sum(r[4] for r in pre) / len(pre)
            dynamic_spacing = max(spacing_px, int(round(avg_stroke * 0.6)))
            total_height = sum(r[3][3] - r[3][1] for r in pre) + dynamic_spacing * (len(pre) - 1)

        fill_applied = True

    # ------------------------------------------------------------------
    # POSICIONAMENTO VERTICAL
    # ------------------------------------------------------------------
    # Decide o posicionamento vertical:
    # - Se o bloco cabe no bbox: âncora centralizada no centro vertical do bbox.
    # - Se o bloco excede o bbox: centraliza o BLOCO no centro vertical do bbox.
    # - Se vertical_fill está ativo e o bloco é menor que o bbox (mesmo após
    #   ampliar): DISTRIBUI as linhas pela altura do bbox (topo da primeira no
    #   topo do bbox, base da última no fundo do bbox), para cobrir o retângulo.
    anchor_y_top: int
    use_shadow = shadow and fill_applied
    shadow_offset = max(1, int(round(avg_stroke * shadow_offset_ratio))) if use_shadow else 0

    if fill_applied and total_height < area_h:
        # Distribui as linhas pela altura do bbox para cobrir o retângulo.
        if len(pre) == 1:
            # 1 linha: centraliza no bbox verticalmente para cobertura
            # equilibrada (deixa folga igual em cima e embaixo).
            line_h = pre[0][3][3] - pre[0][3][1]
            single_y_top = int(round(cy - line_h / 2 - pre[0][3][1]))
            positions_y_calc = [single_y_top]
        else:
            # Múltiplas linhas: topo da primeira no bbox_top, base da última
            # no bbox_bottom, linhas intermediárias igualmente espaçadas.
            sum_heights = sum(r[3][3] - r[3][1] for r in pre)
            free_space = area_h - sum_heights
            gaps = len(pre) - 1
            distributed_spacing = free_space // gaps if gaps > 0 else 0
            first_h = pre[0][3][3] - pre[0][3][1]
            first_y_top = y1  # bbox_top
            positions_y_calc = [first_y_top]
            current_bottom = first_y_top + first_h
            for i in range(1, len(pre)):
                h_i = pre[i][3][3] - pre[i][3][1]
                y_top_i = current_bottom + distributed_spacing
                positions_y_calc.append(y_top_i)
                current_bottom = y_top_i + h_i
        # Atribui âncora a partir do cálculo distribuído.
        anchor_y_top = positions_y_calc[anchor_idx]
        positions_y = positions_y_calc
    elif total_height <= area_h:
        anchor_y_top = int(round(cy - anchor_h / 2 - anchor_bbox[1]))
        # Reempilha usando positions_y normal.
        positions_y = [None] * len(pre)
        positions_y[anchor_idx] = anchor_y_top
        current_top = anchor_y_top
        for i in range(anchor_idx - 1, -1, -1):
            text, font, size, bbox, stroke = pre[i]
            h = bbox[3] - bbox[1]
            y_top = current_top - h - dynamic_spacing
            positions_y[i] = y_top
            current_top = y_top
        current_bottom = anchor_y_top + anchor_h
        for i in range(anchor_idx + 1, len(pre)):
            text, font, size, bbox, stroke = pre[i]
            h = bbox[3] - bbox[1]
            y_top = current_bottom + dynamic_spacing
            positions_y[i] = y_top
            current_bottom = y_top + h
    else:
        block_top = int(round(cy - total_height / 2))
        offset_to_anchor = sum(pre[i][3][3] - pre[i][3][1] for i in range(anchor_idx)) + dynamic_spacing * anchor_idx
        anchor_y_top = block_top + offset_to_anchor - pre[anchor_idx][3][1]
        positions_y = [None] * len(pre)
        positions_y[anchor_idx] = anchor_y_top
        current_top = anchor_y_top
        for i in range(anchor_idx - 1, -1, -1):
            text, font, size, bbox, stroke = pre[i]
            h = bbox[3] - bbox[1]
            y_top = current_top - h - dynamic_spacing
            positions_y[i] = y_top
            current_top = y_top
        current_bottom = anchor_y_top + anchor_h
        for i in range(anchor_idx + 1, len(pre)):
            text, font, size, bbox, stroke = pre[i]
            h = bbox[3] - bbox[1]
            y_top = current_bottom + dynamic_spacing
            positions_y[i] = y_top
            current_bottom = y_top + h

    # Log do preenchimento vertical, se aplicado.
    if fill_applied:
        print(f"[VFill] bbox {item_bbox} ({area_w}x{area_h}px), bloco final {total_height}px")
        for line in fill_log:
            print(line)
        if use_shadow:
            print(f"[VFill] sombra ativada: offset {shadow_offset}px, cor {shadow_color}")

    anchor_x = int(round(cx - anchor_w / 2 - anchor_bbox[0]))

    # Constrói RenderedLine final.
    out: list[RenderedLine] = []
    for i, (text, font, size, bbox, stroke) in enumerate(pre):
        w = bbox[2] - bbox[0]
        x = int(round(cx - w / 2 - bbox[0]))
        y = positions_y[i]
        color = line_colors[i % len(line_colors)]
        out.append(RenderedLine(
            text=text,
            font=font,
            font_size=size,
            color=color,
            stroke=stroke,
            stroke_color=stroke_color,
            bbox=bbox,
            x=x,
            y=y,
            shadow=use_shadow,
            shadow_color=shadow_color,
            shadow_offset=shadow_offset,
        ))
    return out


# ---------------------------------------------------------------------------
# Coordenadas
# ---------------------------------------------------------------------------
def normalize_bbox_to_video(
    bbox: tuple[int, int, int, int] | None,
    ocr_report: dict[str, Any],
    video_size: tuple[int, int],
) -> tuple[int, int, int, int]:
    """Garante que o bbox esteja na resolução do vídeo.

    O analisar_video.py extrai quadros na resolução original, então em geral
    não há conversão. Esta função apenas valida e, se o relatório trouxer
    dimensões diferentes do vídeo, escala proporcionalmente.
    """
    if bbox is None:
        raise SubstitutionError("bbox ausente no segmento OCR.")

    video = ocr_report.get("video") or {}
    src_w = int(video.get("width") or video_size[0])
    src_h = int(video.get("height") or video_size[1])

    x1, y1, x2, y2 = bbox
    if src_w == video_size[0] and src_h == video_size[1]:
        return (x1, y1, x2, y2)

    sx = video_size[0] / src_w
    sy = video_size[1] / src_h
    return (
        int(round(x1 * sx)),
        int(round(y1 * sy)),
        int(round(x2 * sx)),
        int(round(y2 * sy)),
    )


def get_video_size(video_path: Path) -> tuple[int, int]:
    """Largura/altura do vídeo via FFprobe."""
    cmd = [
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height",
        "-of", "csv=p=0",
        str(video_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise SubstitutionError(
            f"FFprobe falhou ao ler dimensões do vídeo: {result.stderr.strip()}"
        )
    parts = result.stdout.strip().split(",")
    if len(parts) < 2:
        raise SubstitutionError(f"FFprobe retornou formato inesperado: {result.stdout!r}")
    return int(parts[0]), int(parts[1])


# ---------------------------------------------------------------------------
# Desenho
# ---------------------------------------------------------------------------
def draw_overlay(
    items: list[OverlayItem],
    video_size: tuple[int, int],
    output_path: Path,
) -> None:
    overlay = Image.new("RGBA", video_size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    for item in items:
        print(f"\n[Overlay] Texto original: {item.segment.text!r}")
        print(f"[Overlay] Substituição:   {item.substitution.replacement!r}")
        print(f"[Overlay] BBox OCR:       {item.bbox}  ({item.bbox[2]-item.bbox[0]}x{item.bbox[3]-item.bbox[1]} px)")
        for i, line in enumerate(item.lines, start=1):
            shadow_str = f" | sombra offset {line.shadow_offset}px" if line.shadow else ""
            img_str = " | imagem esticada" if line.rendered_image is not None else ""
            print(
                f"  Linha {i}: {line.text!r} | "
                f"fonte {line.font_size}px | "
                f"largura {line.width}px | "
                f"altura {line.height}px | "
                f"stroke {line.stroke}px | "
                f"cor {line.color}{shadow_str}{img_str} | "
                f"pos ({line.x}, {line.y})"
            )

            # --- Caso 1: linha já vem como imagem renderizada (fill_rectangle) ---
            if line.rendered_image is not None:
                # Sombra suave (blur): cria silhueta, aplica GaussianBlur e cola
                # deslocada. O blur evita o efeito de "texto duplicado" que
                # acontecia com a silhueta dura.
                if line.shadow and line.shadow_offset > 0:
                    silhouette = _make_shadow_silhouette(line.rendered_image, line.shadow_color)
                    # Blur proporcional ao offset: sombra mais suave para offsets pequenos.
                    blur_radius = max(2, line.shadow_offset)
                    silhouette = silhouette.filter(ImageFilter.GaussianBlur(radius=blur_radius))
                    overlay.paste(
                        silhouette,
                        (line.x + line.shadow_offset, line.y + line.shadow_offset),
                        silhouette,
                    )
                # Cola a imagem principal (texto + contorno, possivelmente esticada).
                overlay.paste(line.rendered_image, (line.x, line.y), line.rendered_image)
                continue

            # --- Caso 2: desenho direto via draw.text (modo normal/VFill) ---
            # Sombra suave para texto desenhado diretamente: renderiza em imagem
            # temporária, aplica blur e cola deslocada.
            if line.shadow and line.shadow_offset > 0:
                # Mede a linha para criar temp image.
                tb = draw.textbbox((0, 0), line.text, font=line.font, stroke_width=line.stroke)
                tw = tb[2] - tb[0]
                th = tb[3] - tb[1]
                pad = line.shadow_offset + 4
                shadow_temp = Image.new("RGBA", (tw + 2 * pad, th + 2 * pad), (0, 0, 0, 0))
                shadow_draw = ImageDraw.Draw(shadow_temp)
                shadow_draw.text(
                    (pad - tb[0], pad - tb[1]),
                    line.text,
                    font=line.font,
                    fill=line.shadow_color,
                    stroke_width=line.stroke,
                    stroke_fill=line.shadow_color,
                )
                blur_radius = max(2, line.shadow_offset)
                shadow_temp = shadow_temp.filter(ImageFilter.GaussianBlur(radius=blur_radius))
                overlay.paste(
                    shadow_temp,
                    (line.x - pad + line.shadow_offset, line.y - pad + line.shadow_offset),
                    shadow_temp,
                )
            # Linha principal (texto + contorno).
            draw.text(
                (line.x, line.y),
                line.text,
                font=line.font,
                fill=line.color,
                stroke_width=line.stroke,
                stroke_fill=line.stroke_color,
            )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    overlay.save(str(output_path))
    print(f"\nSobreposição salva: {output_path}")


# ---------------------------------------------------------------------------
# Prévia
# ---------------------------------------------------------------------------
def extract_video_frame(video_path: Path, time_seconds: float, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-y",
        "-ss", f"{time_seconds:.3f}",
        "-i", str(video_path),
        "-frames:v", "1",
        str(output_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise SubstitutionError(
            f"FFmpeg falhou ao extrair quadro: {result.stderr.strip()}"
        )
    if not output_path.is_file():
        raise SubstitutionError(f"Quadro não gerado: {output_path}")


def create_preview(
    video_path: Path,
    overlay_path: Path,
    output_path: Path,
    *,
    blur_mask_path: Path | None = None,
    preview_time_seconds: float = 0.5,
) -> None:
    frame_path = output_path.with_name("_frame_original_para_previa.png")
    extract_video_frame(video_path, preview_time_seconds, frame_path)

    frame = Image.open(frame_path).convert("RGBA")
    overlay = Image.open(overlay_path).convert("RGBA")
    blur_mask = (
        Image.open(blur_mask_path).convert("L")
        if blur_mask_path is not None
        else None
    )

    if frame.size != overlay.size:
        raise SubstitutionError(
            f"Resolução inesperada: vídeo {frame.size}, sobreposição {overlay.size}. "
            "Regenere a sobreposição a partir do relatório OCR deste vídeo."
        )
    if blur_mask is not None:
        if frame.size != blur_mask.size:
            raise SubstitutionError(
                f"Resolução inesperada: vídeo {frame.size}, máscara de blur "
                f"{blur_mask.size}. Regenere os arquivos para este vídeo."
            )
        frame = apply_text_background_blur(frame, blur_mask)

    result = Image.alpha_composite(frame, overlay)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    result.convert("RGB").save(str(output_path), quality=92)
    print(f"Prévia salva:        {output_path}")

    # Limpeza do quadro temporário.
    try:
        frame_path.unlink()
    except OSError:
        pass


def create_text_blur_mask(
    bboxes: Sequence[tuple[int, int, int, int]],
    video_size: tuple[int, int],
) -> Image.Image:
    """Cria máscara com bordas suaves para borrar o texto original sob cada bbox."""
    width, height = video_size
    mask = Image.new("L", video_size, 0)
    draw = ImageDraw.Draw(mask)
    for x1, y1, x2, y2 in bboxes:
        padding = max(6, int(round(min(x2 - x1, y2 - y1) * 0.12)))
        draw.rectangle(
            (
                max(0, x1 - padding),
                max(0, y1 - padding),
                min(width, x2 + padding),
                min(height, y2 + padding),
            ),
            fill=255,
        )
    return mask.filter(
        ImageFilter.GaussianBlur(radius=DEFAULT_TEXT_BLUR_MASK_FEATHER)
    )


def apply_text_background_blur(
    frame: Image.Image,
    blur_mask: Image.Image,
) -> Image.Image:
    """Aplica blur apenas nas áreas brancas da máscara."""
    if frame.size != blur_mask.size:
        raise SubstitutionError(
            f"Resolução incompatível para blur: quadro {frame.size}, "
            f"máscara {blur_mask.size}."
        )
    blurred_frame = frame.filter(
        ImageFilter.GaussianBlur(radius=DEFAULT_TEXT_BACKGROUND_BLUR_RADIUS)
    )
    return Image.composite(blurred_frame, frame, blur_mask.convert("L"))


# ---------------------------------------------------------------------------
# Integração com editor_video.py (FFmpeg overlay)
# ---------------------------------------------------------------------------
def build_overlay_ffmpeg_command(
    video_path: Path,
    overlay_png: Path,
    output_path: Path,
    *,
    video_size: tuple[int, int] | None = None,
    encoder: str = "auto",
) -> list[str]:
    """Constrói o comando FFmpeg para aplicar a sobreposição ao vídeo.

    Requisitos honrados:
    - Preserva áudio original (stream copy quando possível).
    - Não altera velocidade, duração, cortes, zoom ou enquadramento.
    - Usa overlay=0:0 (a sobreposição tem a mesma resolução do vídeo).
    """
    ffmpeg = "ffmpeg"
    cmd: list[str] = [
        ffmpeg, "-hide_banner", "-y",
        "-i", str(video_path),
        "-i", str(overlay_png),
    ]

    if video_size is not None:
        filter_complex = (
            f"[1:v]scale={video_size[0]}:{video_size[1]}[ov];"
            f"[0:v][ov]overlay=0:0[v]"
        )
    else:
        filter_complex = "[0:v][1:v]overlay=0:0[v]"
    cmd += ["-filter_complex", filter_complex, "-map", "[v]", "-map", "0:a?"]

    # Áudio: copiar quando existente.
    cmd += ["-c:a", "copy"]

    # Vídeo: libx264 por padrão (compatível). encoder=nvenc disponível via editor_video.
    if encoder == "nvenc":
        cmd += ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", "21", "-b:v", "0"]
    else:
        cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "20"]

    cmd += ["-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output_path)]
    return cmd


# ---------------------------------------------------------------------------
# Orquestração
# ---------------------------------------------------------------------------
def _bbox_overlap_ratio(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    """Calcula Intersection over Min Area entre dois bboxes.

    Usa min area (não union) para detectar sobreposições parciais onde um
    bbox menor está parcialmente dentro de um maior. IoU clássico falha
    nesses casos porque a union é dominada pelo bbox maior.
    """
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    area_a = (ax2 - ax1) * (ay2 - ay1)
    area_b = (bx2 - bx1) * (by2 - by1)
    return inter / max(1, min(area_a, area_b))


def _resolve_overlapping_bboxes(
    matches: list[tuple[OCRSegment, Substitution]],
    *,
    overlap_threshold: float = 0.35,
) -> list[tuple[OCRSegment, Substitution]]:
    """Remove substituições cujos bboxes se sobrepõem significativamente.

    Quando dois segmentos têm bboxes sobrepostos (intersection/min_area >
    threshold), mantém apenas o de maior área. O menor é descartado com
    aviso. Isso evita que duas substituições sejam desenhadas na mesma
    região, criando texto sobreposto e ilegível.
    """
    if len(matches) <= 1:
        return matches

    result: list[tuple[OCRSegment, Substitution]] = []
    skipped_overlap: list[str] = []

    for seg, sub in matches:
        if seg.bbox is None:
            result.append((seg, sub))
            continue
        # Compara com todos os já aceitos.
        overlaps = False
        for i, (acc_seg, _) in enumerate(result):
            if acc_seg.bbox is None:
                continue
            ratio = _bbox_overlap_ratio(seg.bbox, acc_seg.bbox)
            if ratio > overlap_threshold:
                # Sobrepõe. Mantém o de maior área.
                seg_area = (seg.bbox[2] - seg.bbox[0]) * (seg.bbox[3] - seg.bbox[1])
                acc_area = (acc_seg.bbox[2] - acc_seg.bbox[0]) * (acc_seg.bbox[3] - acc_seg.bbox[1])
                if seg_area > acc_area:
                    # Novo é maior: substitui o aceito.
                    skipped_overlap.append(
                        f"bbox sobreposto (overlap={ratio:.2f}) com {seg.text!r}: "
                        f"descartado {acc_seg.text!r} (menor área)"
                    )
                    result[i] = (seg, sub)
                else:
                    # Aceito é maior: descarta o novo.
                    skipped_overlap.append(
                        f"bbox sobreposto (overlap={ratio:.2f}) com {acc_seg.text!r}: "
                        f"descartado {seg.text!r} (menor área)"
                    )
                overlaps = True
                break
        if not overlaps:
            result.append((seg, sub))

    if skipped_overlap:
        print("\nAvisos (bboxes sobrepostos — mantido apenas o maior):")
        for msg in skipped_overlap:
            print(f"  - {msg}")

    return result


def build_overlay_items(
    ocr_report: dict[str, Any],
    substitutions_data: dict[str, Any],
    video_size: tuple[int, int],
    *,
    max_font: int,
    min_font: int,
    readable_font: int,
    width_ratio: float,
    max_lines: int,
    spacing_px: int,
    line_colors: Sequence[str],
    stroke_color: str,
    stroke_ratio: float,
    fill_rectangle: bool = True,
    fill_rectangle_line_height_ratio: float = DEFAULT_FILL_RECTANGLE_LINE_HEIGHT_RATIO,
    fill_rectangle_width_tolerance: float = DEFAULT_FILL_RECTANGLE_WIDTH_TOLERANCE,
    fill_rectangle_render_scale: int = DEFAULT_FILL_RECTANGLE_RENDER_SCALE,
    vertical_fill: bool = True,
    vertical_fill_tolerance: float = DEFAULT_VERTICAL_FILL_TOLERANCE,
    vertical_fill_width_overflow: float = DEFAULT_VERTICAL_FILL_WIDTH_OVERFLOW,
    vertical_stroke_boost: float = DEFAULT_VERTICAL_STROKE_BOOST,
    shadow: bool = True,
    shadow_color: str = DEFAULT_SHADOW_COLOR,
    shadow_offset_ratio: float = DEFAULT_SHADOW_OFFSET_RATIO,
) -> list[OverlayItem]:
    segments = extract_segments(ocr_report)
    substitutions = extract_substitutions(substitutions_data)
    if not substitutions:
        raise SubstitutionError(
            "substituicao_textos.json não contém substituições válidas."
        )

    matches = match_segments_to_substitutions(segments, substitutions)

    # Detecta e resolve bboxes sobrepostos: se dois segmentos têm bboxes que
    # se sobrepõem significativamente (IoU > 0.3), mantém apenas o maior
    # (por área) e descarta o menor. Isso evita que duas substituições
    # diferentes sejam desenhadas na mesma região, criando texto sobreposto.
    matches = _resolve_overlapping_bboxes(matches)

    items: list[OverlayItem] = []
    skipped: list[str] = []
    for seg, sub in matches:
        if seg.bbox is None:
            skipped.append(f"sem bbox: {seg.text!r}")
            continue
        bbox = normalize_bbox_to_video(seg.bbox, ocr_report, video_size)
        if fill_rectangle:
            lines = layout_fill_rectangle(
                bbox,
                sub.replacement,
                video_size=video_size,
                max_font=max_font,
                min_font=min_font,
                readable_font=readable_font,
                max_lines=max_lines,
                spacing_px=spacing_px,
                line_colors=line_colors,
                stroke_color=stroke_color,
                stroke_ratio=stroke_ratio,
                shadow=shadow,
                shadow_color=shadow_color,
                shadow_offset_ratio=shadow_offset_ratio,
                line_height_ratio=fill_rectangle_line_height_ratio,
                width_tolerance=fill_rectangle_width_tolerance,
                render_scale=fill_rectangle_render_scale,
            )
            # Fallback: se o fill_rectangle produziu distorção excessiva
            # (stretch horizontal > 1.5x ou fonte < readable_font), volta ao
            # layout normal+VFill para este item. fill_rectangle é ideal para
            # textos curtos em bboxes grandes; para textos longos em bboxes
            # pequenos, o layout normal preserva melhor a legibilidade.
            needs_fallback = False
            for ln in lines:
                if ln.font_size < readable_font:
                    needs_fallback = True
                    break
                # ln.bbox inclui o tamanho final; compara com a fonte para
                # inferir distorção: se largura_final / fonte > 25, provável
                # excesso de stretch/tracking.
                if ln.width > 0 and ln.font_size > 0:
                    ratio = ln.width / ln.font_size
                    if ratio > 30:  # texto muito "espalhado"
                        needs_fallback = True
                        break
            if needs_fallback:
                print(f"[FillRect] fallback ao layout normal para {seg.text!r} "
                      f"(texto longo para bbox pequeno)")
                lines = layout_overlay_item(
                    bbox,
                    sub.replacement,
                    video_size=video_size,
                    max_font=max_font,
                    min_font=min_font,
                    readable_font=readable_font,
                    width_ratio=width_ratio,
                    max_lines=max_lines,
                    spacing_px=spacing_px,
                    line_colors=line_colors,
                    stroke_color=stroke_color,
                    stroke_ratio=stroke_ratio,
                    vertical_fill=vertical_fill,
                    vertical_fill_tolerance=vertical_fill_tolerance,
                    vertical_fill_width_overflow=vertical_fill_width_overflow,
                    vertical_stroke_boost=vertical_stroke_boost,
                    shadow=shadow,
                    shadow_color=shadow_color,
                    shadow_offset_ratio=shadow_offset_ratio,
                )
        else:
            lines = layout_overlay_item(
                bbox,
                sub.replacement,
                video_size=video_size,
                max_font=max_font,
                min_font=min_font,
                readable_font=readable_font,
                width_ratio=width_ratio,
                max_lines=max_lines,
                spacing_px=spacing_px,
                line_colors=line_colors,
                stroke_color=stroke_color,
                stroke_ratio=stroke_ratio,
                vertical_fill=vertical_fill,
                vertical_fill_tolerance=vertical_fill_tolerance,
                vertical_fill_width_overflow=vertical_fill_width_overflow,
                vertical_stroke_boost=vertical_stroke_boost,
                shadow=shadow,
                shadow_color=shadow_color,
                shadow_offset_ratio=shadow_offset_ratio,
            )
        items.append(OverlayItem(segment=seg, substitution=sub, bbox=bbox, lines=lines))

    if skipped:
        print("\nAvisos (segmentos ignorados por falta de bbox):")
        for msg in skipped:
            print(f"  - {msg}")

    if not items:
        raise SubstitutionError(
            "Nenhum item válido para sobrepor. Verifique os JSONs e o bbox do OCR."
        )
    return items


def run(
    *,
    video_path: Path,
    ocr_report_path: Path,
    substitutions_path: Path,
    output_dir: Path,
    preview_time_seconds: float,
    max_font: int,
    min_font: int,
    readable_font: int,
    width_ratio: float,
    max_lines: int,
    spacing_px: int,
    line_colors: Sequence[str],
    stroke_color: str,
    stroke_ratio: float,
    fill_rectangle: bool,
    fill_rectangle_line_height_ratio: float,
    fill_rectangle_width_tolerance: float,
    fill_rectangle_render_scale: int,
    vertical_fill: bool,
    vertical_fill_tolerance: float,
    vertical_fill_width_overflow: float,
    vertical_stroke_boost: float,
    shadow: bool,
    shadow_color: str,
    shadow_offset_ratio: float,
    only_overlay: bool,
    only_preview: bool,
) -> dict[str, Path]:
    video_path = resolve_video_input(video_path)
    if not video_path.is_file():
        raise SubstitutionError(f"Vídeo não encontrado: {video_path}")

    ocr_report = load_json(ocr_report_path, "relatório OCR")
    substitutions_data = load_json(substitutions_path, "substituições do Qwen")

    video_size = get_video_size(video_path)
    print(f"\nVídeo:        {video_path}")
    print(f"Resolução:    {video_size[0]} x {video_size[1]}")
    print(f"OCR JSON:     {ocr_report_path}")
    print(f"Qwen JSON:    {substitutions_path}")
    print(f"Saída em:     {output_dir}")

    items = build_overlay_items(
        ocr_report, substitutions_data, video_size,
        max_font=max_font, min_font=min_font, readable_font=readable_font,
        width_ratio=width_ratio,
        max_lines=max_lines, spacing_px=spacing_px,
        line_colors=line_colors, stroke_color=stroke_color,
        stroke_ratio=stroke_ratio,
        fill_rectangle=fill_rectangle,
        fill_rectangle_line_height_ratio=fill_rectangle_line_height_ratio,
        fill_rectangle_width_tolerance=fill_rectangle_width_tolerance,
        fill_rectangle_render_scale=fill_rectangle_render_scale,
        vertical_fill=vertical_fill,
        vertical_fill_tolerance=vertical_fill_tolerance,
        vertical_fill_width_overflow=vertical_fill_width_overflow,
        vertical_stroke_boost=vertical_stroke_boost,
        shadow=shadow,
        shadow_color=shadow_color,
        shadow_offset_ratio=shadow_offset_ratio,
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    overlay_path = output_dir / "sobreposicao_textos.png"
    blur_mask_path = output_dir / "mascara_blur_textos.png"
    preview_path = output_dir / "previa_substituicao.jpg"

    if only_preview and not only_overlay:
        # Se pediu só prévia, ainda precisa gerar overlay primeiro.
        pass

    draw_overlay(items, video_size, overlay_path)
    blur_mask = create_text_blur_mask(
        [item.bbox for item in items],
        video_size,
    )
    blur_mask.save(str(blur_mask_path))
    print(f"Máscara de blur salva: {blur_mask_path}")

    if not only_overlay:
        create_preview(
            video_path, overlay_path, preview_path,
            blur_mask_path=blur_mask_path,
            preview_time_seconds=preview_time_seconds,
        )

    return {
        "overlay": overlay_path,
        "blur_mask": blur_mask_path,
        "preview": preview_path,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Gera sobreposição PNG transparente e prévia JPG com textos substitutos, "
            "a partir dos JSONs do PaddleOCR-VL e do Qwen."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--video", type=Path, default=DEFAULT_VIDEO,
                        help="Vídeo de entrada (padrão: videos/bruto/luzes_natal.mp4)")
    parser.add_argument("--ocr", type=Path, default=DEFAULT_OCR_REPORT,
                        help="Caminho do relatório_ocr_video.json")
    parser.add_argument("--substituicoes", type=Path, default=DEFAULT_SUBSTITUTIONS,
                        help="Caminho do substituicao_textos.json")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR,
                        help="Pasta onde salvar sobreposição e prévia")
    parser.add_argument("--preview-time", type=float, default=0.5,
                        help="Segundo do vídeo usado para a prévia")
    parser.add_argument("--max-font", type=int, default=DEFAULT_MAX_FONT)
    parser.add_argument("--min-font", type=int, default=DEFAULT_MIN_FONT)
    parser.add_argument("--readable-font", type=int, default=DEFAULT_READABLE_FONT,
                        help="Tamanho mínimo considerado legível; abaixo disso tenta mais linhas")
    parser.add_argument("--width-ratio", type=float, default=DEFAULT_WIDTH_RATIO,
                        help="Fração da largura do bbox a cobrir (0..1)")
    parser.add_argument("--max-lines", type=int, default=DEFAULT_MAX_LINES,
                        help="Máximo de linhas por substituição")
    parser.add_argument("--spacing-px", type=int, default=DEFAULT_SPACING_PX,
                        help="Espaçamento vertical extra entre linhas")
    parser.add_argument("--stroke-ratio", type=float, default=DEFAULT_STROKE_RATIO,
                        help="Contorno = max(4, fonte * stroke_ratio)")
    parser.add_argument("--stroke-color", default=DEFAULT_STROKE_COLOR)
    parser.add_argument("--colors", nargs="+", default=list(DEFAULT_LINE_COLORS),
                        help="Cores das linhas em ordem (uma por linha)")
    parser.add_argument("--no-fill-rectangle", action="store_true",
                        help="Desativa o modo preencher retângulo (volta ao layout normal com VFill)")
    parser.add_argument("--fill-rectangle-line-height-ratio", type=float, default=DEFAULT_FILL_RECTANGLE_LINE_HEIGHT_RATIO,
                        help="line_height ≈ font_size * ratio (default 1.20). Ajusta a fonte base para preencher a altura do bbox.")
    parser.add_argument("--fill-rectangle-width-tolerance", type=float, default=DEFAULT_FILL_RECTANGLE_WIDTH_TOLERANCE,
                        help="Aceita largura natural até este fator do bbox_w antes de rejeitar candidato (default 0.30 = 130%%)")
    parser.add_argument("--fill-rectangle-render-scale", type=int, default=DEFAULT_FILL_RECTANGLE_RENDER_SCALE,
                        help="Renderiza em Nx resolução antes de esticar para melhor qualidade (default 2)")
    parser.add_argument("--no-vertical-fill", action="store_true",
                        help="Desativa o modo preenchimento vertical (só relevante com --no-fill-rectangle)")
    parser.add_argument("--vertical-fill-tolerance", type=float, default=DEFAULT_VERTICAL_FILL_TOLERANCE,
                        help="Ativa VFill se bloco < tolerância * altura_bbox (ex.: 0.92 = 92%%)")
    parser.add_argument("--vertical-fill-width-overflow", type=float, default=DEFAULT_VERTICAL_FILL_WIDTH_OVERFLOW,
                        help="Permite largura até este fator do bbox ao ampliar fonte (ex.: 1.12 = 112%%)")
    parser.add_argument("--vertical-stroke-boost", type=float, default=DEFAULT_VERTICAL_STROKE_BOOST,
                        help="Multiplica contorno quando VFill ainda não preenche altura")
    parser.add_argument("--no-shadow", action="store_true",
                        help="Desativa sombra (só ativa por padrão quando VFill é aplicado)")
    parser.add_argument("--shadow-color", default=DEFAULT_SHADOW_COLOR)
    parser.add_argument("--only-overlay", action="store_true",
                        help="Gera sobreposicao_textos.png e mascara_blur_textos.png, sem prévia")
    parser.add_argument("--only-preview", action="store_true",
                        help="Gera apenas previa_substituicao.jpg (gera overlay internamente)")

    args = parser.parse_args()

    try:
        run(
            video_path=args.video,
            ocr_report_path=args.ocr,
            substitutions_path=args.substituicoes,
            output_dir=args.output_dir,
            preview_time_seconds=args.preview_time,
            max_font=args.max_font,
            min_font=args.min_font,
            readable_font=args.readable_font,
            width_ratio=args.width_ratio,
            max_lines=args.max_lines,
            spacing_px=args.spacing_px,
            line_colors=args.colors,
            stroke_color=args.stroke_color,
            stroke_ratio=args.stroke_ratio,
            fill_rectangle=not args.no_fill_rectangle,
            fill_rectangle_line_height_ratio=args.fill_rectangle_line_height_ratio,
            fill_rectangle_width_tolerance=args.fill_rectangle_width_tolerance,
            fill_rectangle_render_scale=args.fill_rectangle_render_scale,
            vertical_fill=not args.no_vertical_fill,
            vertical_fill_tolerance=args.vertical_fill_tolerance,
            vertical_fill_width_overflow=args.vertical_fill_width_overflow,
            vertical_stroke_boost=args.vertical_stroke_boost,
            shadow=not args.no_shadow,
            shadow_color=args.shadow_color,
            shadow_offset_ratio=DEFAULT_SHADOW_OFFSET_RATIO,
            only_overlay=args.only_overlay,
            only_preview=args.only_preview,
        )
        return 0
    except SubstitutionError as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"ERRO INESPERADO: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
