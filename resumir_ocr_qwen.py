"""resumir_ocr_qwen.py

Filtra o relatório OCR completo (gerado por analisar_video.py) e devolve
apenas o essencial para o Qwen sugerir substituições de texto.

Motivação:
- O relatório OCR contém frames[], polygon_points, bbox, bbox_observations,
  raw_json, visualization_dir, ffprobe completo, etc.
- O Qwen só precisa do texto, contexto temporal e contexto do vídeo.
- Coordenadas (bbox) NÃO são enviadas: quem posiciona as sobreposições é o
  preparar_substituicao.py, lendo o relatório OCR completo diretamente.

Saída: dict enxuto, pronto para json.dumps dentro do prompt do Qwen.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def classificar_orientacao(width: int | None, height: int | None) -> str:
    """Classifica orientação a partir das dimensões."""
    if not width or not height:
        return "desconhecida"
    ratio = width / height
    if ratio > 1.2:
        return "horizontal"
    if ratio < 0.85:
        return "vertical"
    return "quadrada"


def calcular_persistencia(
    appearances: int,
    frames_analisados: int,
    intervalo_segundos: float,
    observed_span_seconds: float,
    duration_seconds: float | None,
) -> tuple[bool, str]:
    """Decide se o texto é persistente (presente na maior parte do vídeo).

    Retorna (persistente, observacao) onde observacao é uma string curta
    descrevendo o padrão temporal, útil para o Qwen.
    """
    if frames_analisados <= 0 or duration_seconds is None or duration_seconds <= 0:
        # Sem dados suficientes: classifica como não-persistente.
        return False, "amostragem insuficiente"

    proporcao_aparicoes = appearances / max(1, frames_analisados)
    proporcao_tempo = observed_span_seconds / duration_seconds if duration_seconds else 0.0

    if proporcao_aparicoes >= 0.7 and proporcao_tempo >= 0.6:
        return True, "presente na maior parte do vídeo"
    if proporcao_aparicoes >= 0.4:
        return False, "presente em parte do vídeo"
    if appearances <= 2:
        return False, "aparece pontualmente"
    return False, "aparece esporadicamente"


def extrair_video_resumo(ocr_report: dict[str, Any]) -> dict[str, Any]:
    """Extrai apenas dados essenciais do vídeo."""
    video = ocr_report.get("video") or {}
    width = video.get("width")
    height = video.get("height")
    fps_raw = video.get("frame_rate")
    # frame_rate vem como "24/1" ou None.
    fps_num: float | None = None
    if isinstance(fps_raw, str) and "/" in fps_raw:
        try:
            num, den = fps_raw.split("/", 1)
            den_f = float(den)
            fps_num = float(num) / den_f if den_f else None
        except ValueError:
            fps_num = None
    elif isinstance(fps_raw, (int, float)):
        fps_num = float(fps_raw)

    return {
        "duracao_segundos": round(video.get("duration_seconds"), 2)
        if isinstance(video.get("duration_seconds"), (int, float))
        else None,
        "resolucao": f"{width}x{height}" if width and height else None,
        "orientacao": classificar_orientacao(width, height),
        "fps": round(fps_num, 1) if fps_num is not None else None,
    }


def extrair_amostragem_resumo(ocr_report: dict[str, Any]) -> dict[str, Any]:
    sampling = ocr_report.get("sampling") or {}
    return {
        "quadros_analisados": sampling.get("frames_analyzed"),
        "intervalo_segundos": round(sampling.get("effective_interval_seconds", 0.0), 3)
        if isinstance(sampling.get("effective_interval_seconds"), (int, float))
        else None,
    }


def extrair_textos_resumo(ocr_report: dict[str, Any]) -> list[dict[str, Any]]:
    """Consolida text_segments em lista enxuta para o Qwen.

    Não inclui categorias heuráticas: o próprio Qwen deve inferir a função
    de cada texto a partir do conteúdo (campo "funcao" na resposta).
    """
    segments = ocr_report.get("text_segments") or []
    sampling = ocr_report.get("sampling") or {}
    frames_analisados = int(sampling.get("frames_analyzed", 0) or 0)
    intervalo = float(sampling.get("effective_interval_seconds", 0.0) or 0.0)
    video = ocr_report.get("video") or {}
    duration = video.get("duration_seconds")

    saida: list[dict[str, Any]] = []
    for seg in segments:
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        appearances = int(seg.get("appearances", 0) or 0)
        observed_span = float(seg.get("observed_span_seconds", 0.0) or 0.0)
        first_seen = float(seg.get("first_seen_seconds", 0.0) or 0.0)
        last_seen = float(seg.get("last_observed_seconds", first_seen) or first_seen)

        persistente, observacao_tempo = calcular_persistencia(
            appearances, frames_analisados, intervalo, observed_span, duration,
        )

        saida.append({
            "texto": text,
            "aparecimentos": appearances,
            "primeira_aparicao_seg": round(first_seen, 2),
            "ultima_aparicao_seg": round(last_seen, 2),
            "intervalo_observado_seg": round(observed_span, 2),
            "persistente": persistente,
            "observacao_tempo": observacao_tempo,
        })
    return saida


def resumir_para_qwen(ocr_report: dict[str, Any]) -> dict[str, Any]:
    """Ponto de entrada: filtra o relatório OCR para o essencial do Qwen.

    Não inclui: bbox, polygon_points, frames[], raw_json, visualization_dir,
    bbox_observations, ffprobe completo, paddleocr_vl config, normalized_text.
    """
    video_resumo = extrair_video_resumo(ocr_report)
    amostragem_resumo = extrair_amostragem_resumo(ocr_report)
    textos = extrair_textos_resumo(ocr_report)

    return {
        "video": video_resumo,
        "amostragem": amostragem_resumo,
        "total_textos_distintos": len(textos),
        "textos": textos,
    }


def main() -> int:
    """CLI: lê o relatório OCR, escreve o resumo em JSON."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Filtra relatório_ocr_video.json para o essencial do Qwen.",
    )
    parser.add_argument(
        "ocr_report",
        type=Path,
        help="Caminho do relatorio_ocr_video.json",
    )
    parser.add_argument(
        "-o", "--output",
        type=Path,
        help="Caminho de saída (default: analises/qwen_video/resumo_ocr_para_qwen.json)",
    )
    args = parser.parse_args()

    if not args.ocr_report.is_file():
        raise FileNotFoundError(f"Relatório OCR não encontrado: {args.ocr_report}")

    ocr_report = json.loads(args.ocr_report.read_text(encoding="utf-8"))
    resumo = resumir_para_qwen(ocr_report)

    if args.output:
        out = args.output
    else:
        out = args.ocr_report.parent.parent / "qwen_video" / "resumo_ocr_para_qwen.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(resumo, ensure_ascii=False, indent=2), encoding="utf-8")

    # Comparação de tamanho para inspeção.
    tamanho_original = args.ocr_report.stat().st_size
    tamanho_resumo = out.stat().st_size
    reducao = (1 - tamanho_resumo / max(1, tamanho_original)) * 100

    print(f"Relatório OCR original: {args.ocr_report} ({tamanho_original} bytes)")
    print(f"Resumo para o Qwen:     {out} ({tamanho_resumo} bytes)")
    print(f"Redução:                {reducao:.1f}%")
    print(f"Textos distintos:       {resumo['total_textos_distintos']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
