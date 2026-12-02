# analisar_video.py
"""Extrai quadros de um vídeo e analisa texto com PaddleOCR-VL 1.6.

A integração é deliberadamente independente da interface de captura do usuário:
sem hotkeys, clipboard, bandeja ou restauração de sessão.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

from project_paths import analysis_dir_for, default_config_path, resolve_video_input

DEFAULT_CONFIG: dict[str, Any] = {
    "model": {
        "pipeline_version": "v1.6",
        "device": None,
        "engine": None,
        "vl_rec_model_dir": None,
        "layout_detection_model_dir": None,
    },
    "pipeline": {
        "use_layout_detection": True,
        "use_seal_recognition": True,
        "use_doc_orientation_classify": False,
        "use_doc_unwarping": False,
        "use_chart_recognition": False,
        "use_ocr_for_image_block": False,
        "layout_shape_mode": "auto",
        "layout_nms": True,
        "prompt_label": "ocr",
        "repetition_penalty": 1.0,
        "temperature": 0.0,
        "top_p": 1.0,
        "min_pixels": 147384,
        "max_pixels": 2822400,
        "merge_layout_blocks": True,
        "format_block_content": False,
        "markdown_ignore_labels": [
            "number", "footnote", "header", "header_image",
            "footer", "footer_image", "aside_text",
        ],
    },
}


class VideoAnalysisError(RuntimeError):
    """Erro recuperável da análise de vídeo/OCR."""


@dataclass
class VideoMetadata:
    path: str
    duration_seconds: float
    width: int | None
    height: int | None
    fps: str | None
    video_codec: str | None


def run_command(command: list[str], timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise VideoAnalysisError(f"Executável não encontrado: {command[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise VideoAnalysisError(f"Tempo limite excedido: {command[0]}") from exc


def require_tools() -> tuple[str, str]:
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        missing = [name for name, path in (("ffmpeg.exe", ffmpeg), ("ffprobe.exe", ffprobe)) if not path]
        raise VideoAnalysisError(
            "Não encontrei " + " e ".join(missing) +
            " no PATH. Verifique a variável Path e abra um terminal novo."
        )
    return ffmpeg, ffprobe


def probe_video(ffprobe: str, video_path: Path) -> tuple[VideoMetadata, dict[str, Any]]:
    command = [
        ffprobe, "-v", "error", "-show_entries",
        "format=duration,size,format_name:stream=codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate",
        "-of", "json", str(video_path),
    ]
    result = run_command(command, timeout=90)
    if result.returncode != 0:
        raise VideoAnalysisError(result.stderr.strip() or "FFprobe não conseguiu ler o vídeo.")
    try:
        raw = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise VideoAnalysisError("FFprobe retornou JSON inválido.") from exc

    video_streams = [s for s in raw.get("streams", []) if s.get("codec_type") == "video"]
    if not video_streams:
        raise VideoAnalysisError("O arquivo não contém faixa de vídeo.")
    video = video_streams[0]
    try:
        duration = float(raw.get("format", {}).get("duration"))
    except (TypeError, ValueError):
        raise VideoAnalysisError("Não foi possível determinar a duração do vídeo.")
    if not math.isfinite(duration) or duration <= 0:
        raise VideoAnalysisError("A duração do vídeo é inválida.")

    def to_int(value: Any) -> int | None:
        try:
            return int(value) if value not in (None, "") else None
        except (TypeError, ValueError):
            return None

    fps = video.get("avg_frame_rate") or video.get("r_frame_rate")
    if fps in (None, "0/0"):
        fps = None
    metadata = VideoMetadata(
        path=str(video_path),
        duration_seconds=duration,
        width=to_int(video.get("width")),
        height=to_int(video.get("height")),
        fps=fps,
        video_codec=video.get("codec_name"),
    )
    return metadata, raw


def load_config(config_path: Path | None) -> tuple[dict[str, Any], Path | None]:
    config = json.loads(json.dumps(DEFAULT_CONFIG))
    if config_path is None:
        config_path = default_config_path()
    if config_path is not None:
        if not config_path.is_file():
            raise VideoAnalysisError(f"Arquivo de configuração não encontrado: {config_path}")
        try:
            supplied = json.loads(config_path.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as exc:
            raise VideoAnalysisError(f"JSON inválido em {config_path}: {exc}") from exc
        if not isinstance(supplied, dict):
            raise VideoAnalysisError("A configuração precisa ser um objeto JSON.")
        for section in ("model", "pipeline"):
            section_data = supplied.get(section, {})
            if section_data is not None:
                if not isinstance(section_data, dict):
                    raise VideoAnalysisError(f"A seção '{section}' precisa ser um objeto.")
                config[section].update(section_data)
    # Chaves de interface (hotkey, clipboard, tray, continuous_mode etc.) são
    # intencionalmente ignoradas. Só model e pipeline participam da análise.
    return config, config_path


def extract_frames(
    ffmpeg: str,
    video_path: Path,
    frames_dir: Path,
    *,
    start: float,
    duration: float,
    requested_interval: float,
    max_frames: int,
) -> tuple[list[Path], float]:
    if requested_interval <= 0:
        raise VideoAnalysisError("O intervalo entre quadros precisa ser maior que zero.")
    if max_frames < 1:
        raise VideoAnalysisError("--max-frames precisa ser pelo menos 1.")
    actual_interval = max(requested_interval, duration / max_frames)
    actual_fps = 1.0 / actual_interval
    frames_dir.mkdir(parents=True, exist_ok=True)
    for old in frames_dir.glob("quadro_*.jpg"):
        old.unlink()

    output_pattern = str(frames_dir / "quadro_%05d.jpg")
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-ss", f"{start:.6f}", "-i", str(video_path),
        "-t", f"{duration:.6f}",
        "-vf", f"fps={actual_fps:.10f}",
        "-q:v", "2", "-start_number", "0", output_pattern,
    ]
    result = run_command(command, timeout=max(180, int(duration * 20)))
    if result.returncode != 0:
        raise VideoAnalysisError(result.stderr.strip() or "FFmpeg falhou ao extrair os quadros.")
    frames = sorted(frames_dir.glob("quadro_*.jpg"))
    if not frames:
        raise VideoAnalysisError("Nenhum quadro foi extraído do vídeo.")
    return frames, actual_interval


def json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    # Suporta numpy arrays e escalares sem exigir numpy como dependência direta.
    tolist = getattr(value, "tolist", None)
    if callable(tolist):
        try:
            return json_safe(tolist())
        except Exception:
            pass
    item = getattr(value, "item", None)
    if callable(item):
        try:
            return json_safe(item())
        except Exception:
            pass
    return str(value)


def save_result_json(result: Any, destination: Path) -> dict[str, Any]:
    raw = getattr(result, "json", None)
    if callable(raw):
        raw = raw()
    if isinstance(raw, dict):
        payload = json_safe(raw)
        destination.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return payload

    save_method = getattr(result, "save_to_json", None)
    if callable(save_method):
        save_method(save_path=str(destination))
        if destination.is_file():
            try:
                return json.loads(destination.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                pass
    raise VideoAnalysisError(
        "O PaddleOCR-VL retornou um resultado, mas não encontrei result.json nem save_to_json(). "
        "Confira a versão instalada do PaddleOCR."
    )


def extract_text_blocks(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Extrai textos, rótulos, caixas e polígonos do resultado do PaddleOCR-VL."""
    blocks: list[dict[str, Any]] = []

    # O PaddleOCR-VL pode salvar os dados dentro da chave "res".
    result = payload.get("res", payload)

    if not isinstance(result, dict):
        return blocks

    parsing = result.get("parsing_res_list")

    if isinstance(parsing, list):
        for block in parsing:
            if not isinstance(block, dict):
                continue

            text = block.get("block_content")

            if isinstance(text, str) and text.strip():
                blocks.append({
                    "text": text.strip(),
                    "label": block.get("block_label"),
                    "bbox": json_safe(block.get("block_bbox")),
                    "polygon_points": json_safe(
                        block.get("block_polygon_points")
                    ),
                    "block_id": block.get("block_id"),
                    "block_order": block.get("block_order"),
                })

    if blocks:
        return blocks

    # Fallback para resultados sem layout.
    known_text_keys = {
        "text", "rec_text", "rec_texts",
        "transcription", "block_content"
    }

    found: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if str(key).lower() in known_text_keys:
                    if isinstance(value, str) and value.strip():
                        found.append(value.strip())
                    elif isinstance(value, list):
                        found.extend(
                            str(x).strip()
                            for x in value
                            if isinstance(x, str) and x.strip()
                        )
                else:
                    walk(value)

        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(result)

    seen: set[str] = set()

    for text in found:
        if text not in seen:
            blocks.append({
                "text": text,
                "label": None,
                "bbox": None,
                "polygon_points": None,
            })
            seen.add(text)

    return blocks

    
def build_pipeline(config: dict[str, Any], direct_ocr: bool = False) -> Any:
    try:
        from paddleocr import PaddleOCRVL
    except ImportError as exc:
        raise VideoAnalysisError(
            "Não consegui importar PaddleOCRVL neste Python. Execute o programa no ambiente "
            "Conda/venv onde seu PaddleOCR-VL 1.6 já está instalado. Teste: "
            "python -c \"from paddleocr import PaddleOCRVL; print('PaddleOCR-VL OK')\""
        ) from exc

    model = config["model"]
    pipeline_cfg = config["pipeline"]
    use_layout = False if direct_ocr else bool(pipeline_cfg.get("use_layout_detection", True))

    constructor_args: dict[str, Any] = {
        "pipeline_version": model.get("pipeline_version", "v1.6"),
        "layout_detection_model_dir": model.get("layout_detection_model_dir"),
        "vl_rec_model_dir": model.get("vl_rec_model_dir"),
        "use_layout_detection": use_layout,
        "use_seal_recognition": bool(pipeline_cfg.get("use_seal_recognition", True)),
        "use_doc_orientation_classify": bool(pipeline_cfg.get("use_doc_orientation_classify", False)),
        "use_doc_unwarping": bool(pipeline_cfg.get("use_doc_unwarping", False)),
        "use_chart_recognition": bool(pipeline_cfg.get("use_chart_recognition", False)),
        "use_ocr_for_image_block": bool(pipeline_cfg.get("use_ocr_for_image_block", False)),
        "layout_nms": bool(pipeline_cfg.get("layout_nms", True)),
        "merge_layout_blocks": bool(pipeline_cfg.get("merge_layout_blocks", True)),
        "format_block_content": bool(pipeline_cfg.get("format_block_content", False)),
        "markdown_ignore_labels": pipeline_cfg.get("markdown_ignore_labels", []),
    }
    # None significa deixar PaddleOCR/PaddleX escolher o padrão do ambiente.
    if model.get("device") is not None:
        constructor_args["device"] = model["device"]
    if model.get("engine") is not None:
        constructor_args["engine"] = model["engine"]

    return PaddleOCRVL(**constructor_args)


def prediction_args(config: dict[str, Any], direct_ocr: bool = False) -> dict[str, Any]:
    p = config["pipeline"]
    args: dict[str, Any] = {
        "use_layout_detection": False if direct_ocr else bool(p.get("use_layout_detection", True)),
        "use_seal_recognition": bool(p.get("use_seal_recognition", True)),
        "use_doc_orientation_classify": bool(p.get("use_doc_orientation_classify", False)),
        "use_doc_unwarping": bool(p.get("use_doc_unwarping", False)),
        "use_chart_recognition": bool(p.get("use_chart_recognition", False)),
        "use_ocr_for_image_block": bool(p.get("use_ocr_for_image_block", False)),
        "layout_shape_mode": p.get("layout_shape_mode", "auto"),
        "layout_nms": bool(p.get("layout_nms", True)),
        "prompt_label": p.get("prompt_label", "ocr"),
        "min_pixels": int(p.get("min_pixels", 147384)),
        "max_pixels": int(p.get("max_pixels", 2822400)),
        "merge_layout_blocks": bool(p.get("merge_layout_blocks", True)),
        "format_block_content": bool(p.get("format_block_content", False)),
        "markdown_ignore_labels": p.get("markdown_ignore_labels", []),
    }
    # PaddleOCR-VL 1.6 local reports that these sampling controls are not
    # supported by its local predictor. Keep them in the user's config for
    # compatibility, but do not pass them to predict() and generate warnings.
    return args


def normalized_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def classify_text(text: str) -> list[str]:
    """Classificação heurística inicial de textos promocionais; não é uma inferência de IA."""
    value = normalized_text(text)
    categories: list[str] = []
    if re.search(r"\b(oferta|promo[cç][aã]o|black\s*friday|desconto|cupom|liquida[cç][aã]o)\b", value):
        categories.append("promocional")
    if re.search(r"(?:r\$\s*\d|\b\d+[,.]\d{2}\s*(?:reais|brl)\b)", value):
        categories.append("preco")
    if re.search(r"\b(carrinho|compre|comprar|clique|link|pe[cç]a|garanta|acesse|saiba mais)\b", value):
        categories.append("chamada_para_acao")
    if not categories:
        categories.append("texto_na_tela")
    return categories


def merge_repeated_text(frames: list[dict[str, Any]], interval: float) -> list[dict[str, Any]]:
    occurrences: dict[str, list[dict[str, Any]]] = {}
    for frame in frames:
        for block in frame.get("text_blocks", []):
            text = block.get("text", "").strip()
            key = normalized_text(text)
            if key:
                occurrences.setdefault(key, []).append({
                    "text": text,
                    "time": frame["time_seconds"],
                    "label": block.get("label"),
                    "bbox": block.get("bbox"),
                })

    max_gap = max(1.25, interval * 2.25)
    segments: list[dict[str, Any]] = []

    def finish_segment(segment: dict[str, Any]) -> None:
        segment["last_observed_seconds"] = segment.pop("last_seen_seconds")
        segment["bbox_observation_count"] = len(segment.pop("bbox_observations"))
        segments.append(segment)

    for key, items in occurrences.items():
        items.sort(key=lambda item: item["time"])
        current: dict[str, Any] | None = None
        for item in items:
            if current is None or item["time"] - current["last_seen_seconds"] > max_gap:
                if current is not None:
                    finish_segment(current)
                current = {
                    "text": item["text"],
                    "normalized_text": key,
                    "categories": classify_text(item["text"]),
                    "first_seen_seconds": item["time"],
                    "last_seen_seconds": item["time"],
                    "observed_span_seconds": 0.0,
                    "appearances": 1,
                    "label": item["label"],
                    "bbox": item["bbox"],
                    "bbox_observations": [item["bbox"]] if item["bbox"] is not None else [],
                }
            else:
                current["last_seen_seconds"] = item["time"]
                current["observed_span_seconds"] = round(
                    current["last_seen_seconds"] - current["first_seen_seconds"], 3
                )
                current["appearances"] += 1
                if item["bbox"] is not None:
                    current["bbox_observations"].append(item["bbox"])
        if current is not None:
            finish_segment(current)

    segments.sort(key=lambda item: (item["first_seen_seconds"], item["text"].casefold()))
    return segments


def process_ocr(
    pipeline: Any,
    frame_paths: list[Path],
    *,
    start_seconds: float,
    interval: float,
    batch_size: int,
    predict_kwargs: dict[str, Any],
    output_dir: Path,
    save_visuals: bool,
) -> list[dict[str, Any]]:
    frames_report: list[dict[str, Any]] = []
    raw_dir = output_dir / "resultados_paddleocr"
    visual_root = output_dir / "visualizacoes"
    raw_dir.mkdir(parents=True, exist_ok=True)

    for batch_start in range(0, len(frame_paths), batch_size):
        batch_paths = frame_paths[batch_start:batch_start + batch_size]
        print(f"PaddleOCR-VL: quadros {batch_start + 1}–{batch_start + len(batch_paths)} de {len(frame_paths)}")
        try:
            results = pipeline.predict([str(path) for path in batch_paths], **predict_kwargs)
        except Exception as exc:
            raise VideoAnalysisError(
                f"Falha do PaddleOCR-VL ao analisar o lote iniciado no quadro {batch_start + 1}: {exc}"
            ) from exc
        if not isinstance(results, (list, tuple)):
            try:
                results = list(results)
            except TypeError:
                results = [results]
        if len(results) != len(batch_paths):
            raise VideoAnalysisError(
                f"O PaddleOCR-VL recebeu {len(batch_paths)} quadro(s), mas retornou {len(results)} resultado(s)."
            )

        for offset, (frame_path, result) in enumerate(zip(batch_paths, results)):
            frame_number = batch_start + offset
            timestamp = start_seconds + frame_number * interval
            raw_path = raw_dir / f"{frame_path.stem}_res.json"
            payload = save_result_json(result, raw_path)
            text_blocks = extract_text_blocks(payload)

            visual_dir: str | None = None
            if save_visuals:
                one_visual_dir = visual_root / frame_path.stem
                one_visual_dir.mkdir(parents=True, exist_ok=True)
                save_image_method = getattr(result, "save_to_img", None)
                if callable(save_image_method):
                    try:
                        save_image_method(save_path=str(one_visual_dir))
                        visual_dir = str(one_visual_dir)
                    except Exception as exc:
                        print(f"Aviso: não foi possível salvar visualização de {frame_path.name}: {exc}")

            frames_report.append({
                "frame": frame_path.name,
                "time_seconds": round(timestamp, 3),
                "text_blocks": text_blocks,
                "raw_json": str(raw_path),
                "visualization_dir": visual_dir,
            })
    return frames_report


def print_summary(
    frames: list[dict[str, Any]],
    segments: list[dict[str, Any]],
    *,
    show_frame_detections: bool = False,
) -> None:
    print("\nTEXTOS CONSOLIDADOS NO VÍDEO")
    print("-----------------------------")
    if not segments:
        print("Nenhum bloco de texto foi retornado pelo OCR nos quadros amostrados.")
    for index, segment in enumerate(segments, start=1):
        categories = ", ".join(segment.get("categories", [])) or "não classificado"
        first = segment.get("first_seen_seconds", 0.0)
        last = segment.get("last_observed_seconds", first)
        print(f"{index:2d}. {first:6.2f}s–{last:6.2f}s | {categories}")
        print(f"    {segment.get('text', '').replace(chr(10), ' ')[:220]}")
        print(f"    Detectado em {segment.get('appearances', 0)} quadro(s); intervalo observado: {segment.get('observed_span_seconds', 0.0):.2f}s")
    print(f"\nQuadros analisados: {len(frames)} | segmentos de texto: {len(segments)}")

    if show_frame_detections:
        print("\nDETALHES POR QUADRO")
        print("-------------------")
        for frame in frames:
            for block in frame["text_blocks"]:
                label = f" [{block['label']}]" if block.get("label") else ""
                print(f"{frame['time_seconds']:7.2f}s{label}: {block['text'].replace(chr(10), ' ')[:220]}")


def command_analyze(args: argparse.Namespace) -> int:
    video_path = resolve_video_input(args.input)
    if not video_path.is_file():
        raise VideoAnalysisError(f"Vídeo não encontrado: {video_path}")
    if args.start < 0:
        raise VideoAnalysisError("--start não pode ser negativo.")
    if args.interval <= 0:
        raise VideoAnalysisError("--interval precisa ser maior que zero.")
    if args.batch_size < 1:
        raise VideoAnalysisError("--batch-size precisa ser pelo menos 1.")

    ffmpeg, ffprobe = require_tools()
    metadata, raw_probe = probe_video(ffprobe, video_path)
    if args.start >= metadata.duration_seconds:
        raise VideoAnalysisError("--start está depois do fim do vídeo.")
    available_duration = metadata.duration_seconds - args.start
    requested_duration = args.duration if args.duration is not None else available_duration
    if requested_duration <= 0:
        raise VideoAnalysisError("--duration precisa ser maior que zero.")
    actual_duration = min(requested_duration, available_duration)

    output_dir = Path(args.output).expanduser().resolve() if args.output else analysis_dir_for(video_path)
    output_dir.mkdir(parents=True, exist_ok=True)
    frames_dir = output_dir / "quadros"
    config_path = Path(args.config).expanduser().resolve() if args.config else None
    config, resolved_config_path = load_config(config_path)

    print("\nANÁLISE VISUAL DO VÍDEO")
    print("-----------------------")
    print(f"Arquivo:       {video_path}")
    print(f"Duração total: {metadata.duration_seconds:.3f} s")
    print(f"Resolução:     {metadata.width} x {metadata.height}")
    print(f"Amostragem:    a cada {args.interval:.2f} s (máximo {args.max_frames} quadros)")
    print(f"Configuração:  {resolved_config_path or 'padrão interno'}")
    print(f"PaddleOCR-VL:  {config['model'].get('pipeline_version', 'v1.6')}")

    frames, actual_interval = extract_frames(
        ffmpeg, video_path, frames_dir,
        start=args.start,
        duration=actual_duration,
        requested_interval=args.interval,
        max_frames=args.max_frames,
    )
    print(f"Quadros extraídos: {len(frames)} | intervalo efetivo: {actual_interval:.3f} s")

    use_layout = False if args.direct_ocr else bool(config["pipeline"].get("use_layout_detection", True))
    if use_layout and config["pipeline"].get("prompt_label"):
        print("Nota: prompt_label='ocr' está configurado, mas a API só o aplica quando use_layout_detection=False.")
    if args.direct_ocr:
        print("Modo OCR direto: use_layout_detection foi desativado apenas para este teste.")

    pipeline = build_pipeline(config, direct_ocr=args.direct_ocr)
    frames_report = process_ocr(
        pipeline,
        frames,
        start_seconds=args.start,
        interval=actual_interval,
        batch_size=args.batch_size,
        predict_kwargs=prediction_args(config, direct_ocr=args.direct_ocr),
        output_dir=output_dir,
        save_visuals=not args.no_visuals,
    )
    segments = merge_repeated_text(frames_report, actual_interval)

    report = {
        "analysis_version": "0.3.1",
        "text_classification": "heuristic_rules_v1",
        "video": asdict(metadata),
        "sampling": {
            "start_seconds": args.start,
            "duration_seconds": actual_duration,
            "requested_interval_seconds": args.interval,
            "effective_interval_seconds": actual_interval,
            "frames_analyzed": len(frames_report),
        },
        "paddleocr_vl": {
            "pipeline_version": config["model"].get("pipeline_version", "v1.6"),
            "device": config["model"].get("device"),
            "engine": config["model"].get("engine"),
            "use_layout_detection": use_layout,
            "prompt_label": config["pipeline"].get("prompt_label"),
            "direct_ocr_override": bool(args.direct_ocr),
            "config_file": str(resolved_config_path) if resolved_config_path else None,
        },
        "frames": frames_report,
        "text_segments": segments,
        "ffprobe": raw_probe,
    }
    report_path = output_dir / "relatorio_ocr_video.json"
    report_path.write_text(json.dumps(json_safe(report), ensure_ascii=False, indent=2), encoding="utf-8")

    print_summary(frames_report, segments, show_frame_detections=args.show_frame_detections)
    print("\nANÁLISE CONCLUÍDA")
    print("-----------------")
    print(f"Quadros:       {frames_dir}")
    print(f"Resultados:    {output_dir / 'resultados_paddleocr'}")
    if not args.no_visuals:
        print(f"Visualizações: {output_dir / 'visualizacoes'}")
    print(f"Relatório:     {report_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extrai quadros de um vídeo e analisa textos usando PaddleOCR-VL 1.6."
    )
    parser.add_argument("input", help="Caminho do vídeo")
    parser.add_argument("-o", "--output", help="Pasta de saída (padrão: analises/<nome-do-video>)")
    parser.add_argument("--config", help="JSON do PaddleOCR; aceita o config.json original da sua aplicação")
    parser.add_argument("--start", type=float, default=0.0, help="Início da análise em segundos")
    parser.add_argument("--duration", type=float, help="Duração a analisar; padrão: até o fim do vídeo")
    parser.add_argument("--interval", type=float, default=0.5, help="Intervalo de amostragem em segundos")
    parser.add_argument("--max-frames", type=int, default=40, help="Limite de quadros; aumenta o intervalo se necessário")
    parser.add_argument("--batch-size", type=int, default=1, help="Quadros por chamada do PaddleOCR-VL (1 economiza VRAM)")
    parser.add_argument("--direct-ocr", action="store_true", help="Desativa layout detection para ativar prompt_label='ocr'")
    parser.add_argument("--no-visuals", action="store_true", help="Não salva imagens de visualização do PaddleOCR")
    parser.add_argument("--show-frame-detections", action="store_true", help="Mostra também cada ocorrência de texto em cada quadro")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return command_analyze(args)
    except (VideoAnalysisError, OSError, ValueError, TypeError) as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
