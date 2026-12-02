#!/usr/bin/env python3
"""Localiza produtos, pessoas e objetos em quadros de vídeo com PaddleX GroundingDINO.

Exemplo:
  python detectar_produtos_video.py <relatorio_ocr_video.json> \\
    --prompt "christmas lights . curtain lights . LED string lights . person ." \\
    --device gpu:0 --limit 4

Não realiza segmentação nem remoção de fundo.
"""
from __future__ import annotations

import argparse
import ast
import json
import math
import re
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


class DetectionError(RuntimeError):
    pass


def json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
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


def parse_possible_dict(value: Any) -> Any:
    """PaddleX versões diferentes podem expor result.json como dict ou texto."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            try:
                return ast.literal_eval(value)
            except (ValueError, SyntaxError):
                return None
    return None


def load_result_payload(result: Any) -> dict[str, Any]:
    raw = getattr(result, "json", None)
    if callable(raw):
        raw = raw()
    parsed = parse_possible_dict(raw)
    if isinstance(parsed, dict):
        # A API atual documenta {"res": {...}}; algumas versões já retornam a raiz.
        root = parsed.get("res", parsed)
        if isinstance(root, str):
            root = parse_possible_dict(root)
        if isinstance(root, dict):
            return {"res": root} if "boxes" in root else parsed

    save_method = getattr(result, "save_to_json", None)
    if callable(save_method):
        with tempfile.TemporaryDirectory(prefix="groundingdino_") as tmp:
            save_method(save_path=tmp)
            candidates = list(Path(tmp).glob("*.json"))
            if candidates:
                loaded = json.loads(candidates[0].read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    return loaded
    raise DetectionError("Não consegui interpretar o resultado JSON do PaddleX GroundingDINO.")


def load_frames(source: Path) -> tuple[list[dict[str, Any]], Path]:
    if source.is_file() and source.suffix.lower() == ".json":
        try:
            report = json.loads(source.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DetectionError(f"Não foi possível ler o relatório OCR: {exc}") from exc
        raw_frames = report.get("frames")
        if not isinstance(raw_frames, list) or not raw_frames:
            raise DetectionError("O relatório OCR não contém uma lista 'frames'.")
        frames_dir = source.parent / "quadros"
        frames: list[dict[str, Any]] = []
        for item in raw_frames:
            if not isinstance(item, dict) or not item.get("frame"):
                continue
            frame_path = frames_dir / str(item["frame"])
            if not frame_path.is_file():
                raise DetectionError(f"Quadro não encontrado: {frame_path}")
            frames.append({"path": frame_path, "time_seconds": float(item.get("time_seconds", 0.0))})
        if not frames:
            raise DetectionError("O relatório não contém quadros válidos.")
        return frames, source.parent

    if source.is_dir():
        paths = sorted(source.glob("quadro_*.jpg")) or sorted(source.glob("*.jpg"))
        if not paths:
            raise DetectionError(f"Nenhuma imagem JPG encontrada em {source}")
        frames = []
        for index, path in enumerate(paths):
            match = re.search(r"(\d+(?:\.\d+)?)s", path.stem)
            timestamp = float(match.group(1)) if match else float(index)
            frames.append({"path": path, "time_seconds": timestamp})
        return frames, source.parent

    raise DetectionError("Informe relatorio_ocr_video.json ou a pasta que contém os quadros.")


def extract_boxes(payload: dict[str, Any], threshold: float) -> list[dict[str, Any]]:
    root: Any = payload.get("res", payload)
    if isinstance(root, str):
        root = parse_possible_dict(root)
    if not isinstance(root, dict):
        return []
    raw_boxes = root.get("boxes", [])
    if not isinstance(raw_boxes, list):
        return []

    boxes: list[dict[str, Any]] = []
    for raw in raw_boxes:
        if not isinstance(raw, dict):
            continue
        coords = raw.get("coordinate", raw.get("coordinates", raw.get("bbox")))
        try:
            if not isinstance(coords, (list, tuple)) or len(coords) != 4:
                continue
            x1, y1, x2, y2 = (float(v) for v in coords)
            score = float(raw.get("score", raw.get("confidence", 0.0)))
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(v) for v in (x1, y1, x2, y2, score)) or score < threshold:
            continue
        boxes.append({
            "label": str(raw.get("label", raw.get("category", "unknown"))),
            "confidence": round(score, 6),
            "bbox_xyxy": [round(x1, 2), round(y1, 2), round(x2, 2), round(y2, 2)],
            "width": round(max(0.0, x2 - x1), 2),
            "height": round(max(0.0, y2 - y1), 2),
        })
    return boxes


def create_model(device: str, box_threshold: float, text_threshold: float, model_dir: str | None = None) -> Any:
    try:
        from paddlex import create_model
    except ImportError as exc:
        raise DetectionError(
            "Não consegui importar paddlex. Execute no ambiente Conda paddleocr."
        ) from exc

    kwargs: dict[str, Any] = {
        "device": device,
        "thresholds": {"box_threshold": box_threshold, "text_threshold": text_threshold},
    }
    if model_dir:
        kwargs["model_dir"] = model_dir
    try:
        return create_model("GroundingDINO-T", **kwargs)
    except Exception as exc:
        message = str(exc)
        if "download" in message.lower() or "model source" in message.lower() or "bos" in message.lower():
            raise DetectionError(
                "Falha ao baixar os pesos do GroundingDINO-T. Verifique a conexão e tente novamente; "
                "o erro ocorreu no download do modelo, não na leitura do relatório. "
                f"Detalhe: {message}"
            ) from exc
        raise DetectionError(f"Não foi possível carregar GroundingDINO-T: {message}") from exc


def draw_visualization(image_path: Path, boxes: list[dict[str, Any]], output_path: Path) -> None:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:
        raise DetectionError("Pillow é necessário para as imagens de visualização: python -m pip install pillow") from exc

    with Image.open(image_path).convert("RGB") as image:
        draw = ImageDraw.Draw(image)
        try:
            font = ImageFont.truetype("arial.ttf", max(12, image.width // 36))
        except OSError:
            font = ImageFont.load_default()
        for box in boxes:
            x1, y1, x2, y2 = box["bbox_xyxy"]
            label = f"{box['label']} {box['confidence']:.2f}"
            draw.rectangle((x1, y1, x2, y2), outline=(255, 80, 50), width=max(2, image.width // 180))
            left, top, right, bottom = draw.textbbox((x1, max(0, y1 - 20)), label, font=font)
            draw.rectangle((left, top, right, bottom), fill=(255, 80, 50))
            draw.text((left, top), label, fill=(255, 255, 255), font=font)
        image.save(output_path, quality=92)


def box_iou(a: list[float], b: list[float]) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def track_detections(frames: list[dict[str, Any]], iou_threshold: float = 0.08) -> list[dict[str, Any]]:
    """Associação simples entre quadros adjacentes; não é tracking por aparência."""
    tracks: list[dict[str, Any]] = []
    active: list[dict[str, Any]] = []
    next_id = 1
    for frame in frames:
        used_tracks: set[int] = set()
        detections = sorted(frame.get("detections", []), key=lambda d: d.get("confidence", 0), reverse=True)
        for det in detections:
            candidates: list[tuple[float, dict[str, Any]]] = []
            for track in active:
                if track["track_id"] in used_tracks or track["label"].casefold() != det["label"].casefold():
                    continue
                score = box_iou(track["last_bbox"], det["bbox_xyxy"])
                if score >= iou_threshold:
                    candidates.append((score, track))
            if candidates:
                _, chosen = max(candidates, key=lambda item: item[0])
            else:
                chosen = {
                    "track_id": next_id,
                    "label": det["label"],
                    "first_seen_seconds": frame["time_seconds"],
                    "last_seen_seconds": frame["time_seconds"],
                    "frames_seen": 0,
                    "confidence_values": [],
                    "observations": [],
                    "last_bbox": det["bbox_xyxy"],
                }
                tracks.append(chosen)
                active.append(chosen)
                next_id += 1
            used_tracks.add(chosen["track_id"])
            chosen["last_seen_seconds"] = frame["time_seconds"]
            chosen["last_bbox"] = det["bbox_xyxy"]
            chosen["frames_seen"] += 1
            chosen["confidence_values"].append(float(det["confidence"]))
            chosen["observations"].append({
                "time_seconds": frame["time_seconds"],
                "frame": frame["frame"],
                "bbox_xyxy": det["bbox_xyxy"],
                "confidence": det["confidence"],
            })
            det["track_id"] = chosen["track_id"]

    cleaned: list[dict[str, Any]] = []
    for track in tracks:
        scores = track.pop("confidence_values")
        track.pop("last_bbox", None)
        track["mean_confidence"] = round(sum(scores) / len(scores), 4) if scores else None
        track["observed_span_seconds"] = round(track["last_seen_seconds"] - track["first_seen_seconds"], 3)
        cleaned.append(track)
    return cleaned


def process_frames(
    model: Any,
    frames: list[dict[str, Any]],
    *,
    prompt: str,
    box_threshold: float,
    text_threshold: float,
    output_dir: Path,
    save_visuals: bool,
) -> list[dict[str, Any]]:
    raw_dir = output_dir / "resultados_groundingdino"
    visual_dir = output_dir / "visualizacoes_groundingdino"
    raw_dir.mkdir(parents=True, exist_ok=True)
    if save_visuals:
        visual_dir.mkdir(parents=True, exist_ok=True)

    results: list[dict[str, Any]] = []
    for idx, frame in enumerate(frames, start=1):
        path: Path = frame["path"]
        print(f"GroundingDINO: quadro {idx}–{idx} de {len(frames)} | {frame['time_seconds']:.2f}s")
        try:
            predictions = model.predict(
                str(path),
                prompt=prompt,
                thresholds={"box_threshold": box_threshold, "text_threshold": text_threshold},
            )
            predictions = list(predictions)
        except Exception as exc:
            raise DetectionError(f"Falha ao analisar {path.name}: {exc}") from exc
        if not predictions:
            payload = {"res": {"boxes": []}}
        else:
            payload = load_result_payload(predictions[0])
        boxes = extract_boxes(payload, threshold=0.0)
        raw_path = raw_dir / f"{path.stem}_groundingdino.json"
        raw_path.write_text(json.dumps(json_safe(payload), ensure_ascii=False, indent=2), encoding="utf-8")

        visual_path: str | None = None
        if save_visuals:
            output_image = visual_dir / f"{path.stem}_groundingdino.jpg"
            draw_visualization(path, boxes, output_image)
            visual_path = str(output_image)
        results.append({
            "frame": path.name,
            "time_seconds": round(float(frame["time_seconds"]), 3),
            "detections": boxes,
            "raw_json": str(raw_path),
            "visualization": visual_path,
        })
    return results


def summarize(frames: list[dict[str, Any]], tracks: list[dict[str, Any]]) -> dict[str, Any]:
    by_label: dict[str, dict[str, Any]] = {}
    for frame in frames:
        for det in frame["detections"]:
            item = by_label.setdefault(det["label"], {"detections": 0, "frames": set(), "scores": []})
            item["detections"] += 1
            item["frames"].add(frame["frame"])
            item["scores"].append(float(det["confidence"]))
    labels = []
    for label, item in sorted(by_label.items(), key=lambda pair: pair[1]["detections"], reverse=True):
        labels.append({
            "label": label,
            "detections": item["detections"],
            "frames_present": len(item["frames"]),
            "mean_confidence": round(sum(item["scores"]) / len(item["scores"]), 4),
        })
    return {
        "total_frames": len(frames),
        "total_detections": sum(len(frame["detections"]) for frame in frames),
        "labels": labels,
        "tracks": len(tracks),
        "person_detections": sum(x["detections"] for x in labels if x["label"].casefold() in {"person", "people", "human", "man", "woman"}),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Localiza produtos/pessoas com GroundingDINO e rastreia caixas entre quadros.")
    parser.add_argument("source", help="relatorio_ocr_video.json ou pasta quadros")
    parser.add_argument("--prompt", required=True, help='Categorias em inglês separadas por ponto. Ex.: "christmas lights . person ."')
    parser.add_argument("--output", help="Pasta de saída (padrão: <análise>/deteccao_groundingdino)")
    parser.add_argument("--device", default="gpu:0", help="gpu:0 ou cpu")
    parser.add_argument("--box-threshold", type=float, default=0.30)
    parser.add_argument("--text-threshold", type=float, default=0.25)
    parser.add_argument("--limit", type=int, help="Limita quadros para teste")
    parser.add_argument("--model-dir", help="Pasta local do GroundingDINO-T, se já foi baixado manualmente")
    parser.add_argument("--no-visuals", action="store_true")
    args = parser.parse_args()

    try:
        if not args.prompt.strip():
            raise DetectionError("--prompt não pode ficar vazio.")
        for name, value in (("box-threshold", args.box_threshold), ("text-threshold", args.text_threshold)):
            if not 0.0 <= value <= 1.0:
                raise DetectionError(f"--{name} deve estar entre 0 e 1.")
        if args.limit is not None and args.limit < 1:
            raise DetectionError("--limit precisa ser pelo menos 1.")
        source = Path(args.source).expanduser().resolve()
        frames, analysis_dir = load_frames(source)
        if args.limit:
            frames = frames[:args.limit]
        output_dir = Path(args.output).expanduser().resolve() if args.output else analysis_dir / "deteccao_groundingdino"
        output_dir.mkdir(parents=True, exist_ok=True)

        print("\nDETECÇÃO ABERTA DE PRODUTOS, PESSOAS E OBJETOS")
        print("----------------------------------------------")
        print(f"Origem:          {source}")
        print(f"Quadros:         {len(frames)}")
        print(f"Dispositivo:     {args.device}")
        print(f"Prompt:          {args.prompt}")
        print(f"Box threshold:   {args.box_threshold:.2f}")
        print(f"Text threshold:  {args.text_threshold:.2f}")
        print("Modelo:          GroundingDINO-T (PaddleX)")
        print("Segmentação:     desativada")

        model = create_model(args.device, args.box_threshold, args.text_threshold, args.model_dir)
        frame_results = process_frames(
            model,
            frames,
            prompt=args.prompt,
            box_threshold=args.box_threshold,
            text_threshold=args.text_threshold,
            output_dir=output_dir,
            save_visuals=not args.no_visuals,
        )
        tracks = track_detections(frame_results)
        summary = summarize(frame_results, tracks)
        report = {
            "analysis_version": "0.5.0",
            "source_ocr_report": str(source) if source.is_file() else None,
            "model": "GroundingDINO-T",
            "device": args.device,
            "prompt": args.prompt,
            "thresholds": {"box_threshold": args.box_threshold, "text_threshold": args.text_threshold},
            "frames": frame_results,
            "tracks": tracks,
            "summary": summary,
            "limitations": [
                "Detecção aberta usa prompt textual; o resultado depende da descrição e do idioma informado.",
                "IDs de tracking são associações heurísticas por rótulo e IoU entre quadros adjacentes; não são reidentificação visual robusta.",
                "Caixas delimitadoras não segmentam os pixels do objeto nem removem fundo.",
            ],
        }
        report_path = output_dir / "relatorio_groundingdino.json"
        report_path.write_text(json.dumps(json_safe(report), ensure_ascii=False, indent=2), encoding="utf-8")

        print("\nRESUMO")
        print("------")
        print(f"Quadros analisados: {summary['total_frames']}")
        print(f"Detecções:          {summary['total_detections']}")
        print(f"Trilhas estimadas:  {summary['tracks']}")
        if summary["labels"]:
            for item in summary["labels"]:
                print(f"- {item['label']}: {item['detections']} detecção(ões), {item['frames_present']} quadro(s), confiança média {item['mean_confidence']:.3f}")
        else:
            print("Nenhum objeto detectado acima dos limiares definidos.")
        print("\nDETECÇÃO CONCLUÍDA")
        print("------------------")
        print(f"JSONs:          {output_dir / 'resultados_groundingdino'}")
        if not args.no_visuals:
            print(f"Visualizações:  {output_dir / 'visualizacoes_groundingdino'}")
        print(f"Relatório:      {report_path}")
        return 0
    except (DetectionError, OSError, ValueError, TypeError) as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
