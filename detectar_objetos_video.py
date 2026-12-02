#!/usr/bin/env python3
"""Detecta objetos em quadros já extraídos pelo analisador PaddleOCR-VL.

Usa a pipeline oficial PaddleX `object_detection`. Não altera o ambiente,
não instala dependências e não baixa pesos por conta própria: a primeira
criação da pipeline pode baixar o modelo oficial automaticamente.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


class ObjectDetectionError(RuntimeError):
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


def load_frames(source: Path, interval: float, start: float) -> tuple[list[dict[str, Any]], Path]:
    """Accepts the OCR report JSON or the extracted-frames directory."""
    if source.is_file() and source.suffix.lower() == ".json":
        try:
            report = json.loads(source.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ObjectDetectionError(f"Não foi possível ler o relatório OCR: {exc}") from exc
        raw_frames = report.get("frames")
        if not isinstance(raw_frames, list) or not raw_frames:
            raise ObjectDetectionError("O relatório não contém a lista 'frames'.")
        frames_dir = source.parent / "quadros"
        frames: list[dict[str, Any]] = []
        for item in raw_frames:
            if not isinstance(item, dict) or not item.get("frame"):
                continue
            frame_path = frames_dir / str(item["frame"])
            if not frame_path.is_file():
                raise ObjectDetectionError(f"Quadro não encontrado: {frame_path}")
            frames.append({
                "path": frame_path,
                "time_seconds": float(item.get("time_seconds", start)),
            })
        if not frames:
            raise ObjectDetectionError("Nenhum quadro válido foi encontrado no relatório.")
        return frames, source.parent

    if source.is_dir():
        frame_paths = sorted(source.glob("quadro_*.jpg"))
        if not frame_paths:
            frame_paths = sorted(source.glob("*.jpg"))
        if not frame_paths:
            raise ObjectDetectionError(f"Nenhuma imagem JPG encontrada em: {source}")
        frames = [
            {"path": path, "time_seconds": round(start + index * interval, 3)}
            for index, path in enumerate(frame_paths)
        ]
        return frames, source.parent

    raise ObjectDetectionError(
        "Informe o relatorio_ocr_video.json gerado pelo analisador ou a pasta quadros."
    )


def result_to_dict(result: Any) -> dict[str, Any]:
    raw = getattr(result, "json", None)
    if callable(raw):
        raw = raw()
    if isinstance(raw, dict):
        return json_safe(raw)

    # Compatibility fallback for PaddleX result classes exposing save_to_json().
    import tempfile
    with tempfile.TemporaryDirectory(prefix="paddlex_det_") as temp_dir:
        save_method = getattr(result, "save_to_json", None)
        if not callable(save_method):
            raise ObjectDetectionError(
                "Resultado PaddleX sem atributo .json e sem método save_to_json()."
            )
        save_method(save_path=temp_dir)
        candidates = sorted(Path(temp_dir).glob("*.json"))
        if not candidates:
            raise ObjectDetectionError("PaddleX não gerou o JSON da detecção.")
        return json.loads(candidates[0].read_text(encoding="utf-8"))


def extract_boxes(payload: dict[str, Any]) -> list[dict[str, Any]]:
    root = payload.get("res", payload)
    if not isinstance(root, dict):
        return []
    raw_boxes = root.get("boxes", [])
    if not isinstance(raw_boxes, list):
        return []

    boxes: list[dict[str, Any]] = []
    for raw in raw_boxes:
        if not isinstance(raw, dict):
            continue
        coords = raw.get("coordinate", raw.get("bbox"))
        if not isinstance(coords, (list, tuple)) or len(coords) != 4:
            continue
        try:
            x1, y1, x2, y2 = (float(v) for v in coords)
            score = float(raw.get("score", raw.get("confidence", 0.0)))
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(v) for v in (x1, y1, x2, y2, score)):
            continue
        boxes.append({
            "class_id": raw.get("cls_id"),
            "label": str(raw.get("label", "unknown")),
            "confidence": round(score, 6),
            "bbox_xyxy": [round(x1, 2), round(y1, 2), round(x2, 2), round(y2, 2)],
            "width": round(max(0.0, x2 - x1), 2),
            "height": round(max(0.0, y2 - y1), 2),
        })
    return boxes


def create_detector(device: str, model_dir: Path | None = None) -> Any:
    """Cria o detector PaddleX. Aceita pesos oficiais em cache ou modelo local."""
    try:
        import paddlex
    except ImportError as exc:
        raise ObjectDetectionError(
            "Não consegui importar PaddleX. Execute no mesmo ambiente Conda do PaddleOCR-VL."
        ) from exc

    if model_dir is not None:
        if not model_dir.exists() or not model_dir.is_dir():
            raise ObjectDetectionError(f"Pasta do modelo local não encontrada: {model_dir}")
        try:
            # API oficial PaddleX: create_model(model_name, model_dir, device).
            return paddlex.create_model(
                model_name="PicoDet-S",
                model_dir=str(model_dir),
                device=device,
            )
        except Exception as exc:
            raise ObjectDetectionError(
                "O PaddleX não conseguiu carregar o modelo local PicoDet-S. "
                "Confira se --model-dir aponta para a pasta extraída que contém "
                "os arquivos de inferência do modelo. "
                f"Detalhe original: {exc}"
            ) from exc

    try:
        return paddlex.create_pipeline(pipeline="object_detection", device=device)
    except Exception as exc:
        message = str(exc)
        lowered = message.casefold()
        download_markers = (
            "encounter exception when download model",
            "no model source is available",
            "download model from bos",
            "connectionerror",
            "connection reset",
            "timed out",
            "incomplete read",
        )
        dependency_markers = (
            "no module named",
            "module not found",
            "please install paddlex[cv]",
            "cv dependencies",
        )

        if any(marker in lowered for marker in download_markers):
            explanation = (
                "O PaddleX chegou à etapa de baixar os pesos do PicoDet-S, mas o download "
                "do servidor oficial (BOS) falhou. Isso NÃO indica falta de paddlex[cv]. "
                "Tente novamente ou baixe manualmente o arquivo PicoDet-S_infer.tar e "
                "use --model-dir apontando para a pasta extraída."
            )
        elif any(marker in lowered for marker in dependency_markers):
            explanation = (
                "O PaddleX indicou ausência de dependências de visão computacional. "
                "No ambiente Conda paddleocr, consulte a instalação do extra CV: "
                'python -m pip install "paddlex[cv]".'
            )
        else:
            explanation = "Falha ao inicializar a pipeline object_detection do PaddleX."

        raise ObjectDetectionError(f"{explanation} Detalhe original: {message}") from exc


def process_frames(
    detector: Any,
    frames: list[dict[str, Any]],
    *,
    threshold: float,
    output_dir: Path,
    save_visuals: bool,
) -> list[dict[str, Any]]:
    json_dir = output_dir / "resultados_paddlex"
    visual_dir = output_dir / "visualizacoes_objetos"
    json_dir.mkdir(parents=True, exist_ok=True)
    if save_visuals:
        visual_dir.mkdir(parents=True, exist_ok=True)

    frame_results: list[dict[str, Any]] = []
    for index, frame in enumerate(frames, start=1):
        frame_path: Path = frame["path"]
        print(f"PaddleX detecção: quadro {index}–{index} de {len(frames)}")
        try:
            predictions = detector.predict(str(frame_path), threshold=threshold)
            predictions = list(predictions)
        except Exception as exc:
            raise ObjectDetectionError(
                f"Falha na detecção do quadro {frame_path.name}: {exc}"
            ) from exc

        if not predictions:
            payload: dict[str, Any] = {"res": {"boxes": []}}
            result = None
        else:
            result = predictions[0]
            payload = result_to_dict(result)

        boxes = extract_boxes(payload)
        raw_path = json_dir / f"{frame_path.stem}_objetos.json"
        raw_path.write_text(
            json.dumps(json_safe(payload), ensure_ascii=False, indent=2), encoding="utf-8"
        )

        frame_visual: str | None = None
        if save_visuals and result is not None:
            save_image = getattr(result, "save_to_img", None)
            if callable(save_image):
                try:
                    save_image(save_path=str(visual_dir))
                    # PaddleX names the image from the input frame basename.
                    candidates = list(visual_dir.glob(f"{frame_path.stem}.*"))
                    frame_visual = str(candidates[0]) if candidates else str(visual_dir)
                except Exception as exc:
                    print(f"Aviso: visualização não salva para {frame_path.name}: {exc}")

        frame_results.append({
            "frame": frame_path.name,
            "time_seconds": round(float(frame["time_seconds"]), 3),
            "detections": boxes,
            "raw_json": str(raw_path),
            "visualization": frame_visual,
        })

    return frame_results


def summarize(frames: list[dict[str, Any]]) -> dict[str, Any]:
    class_counts: Counter[str] = Counter()
    class_frames: dict[str, set[str]] = defaultdict(set)
    class_scores: dict[str, list[float]] = defaultdict(list)
    person_detections = 0
    frames_with_person = 0

    for frame in frames:
        frame_has_person = False
        for det in frame["detections"]:
            label = str(det["label"])
            class_counts[label] += 1
            class_frames[label].add(frame["frame"])
            class_scores[label].append(float(det["confidence"]))
            if label.casefold() in {"person", "people", "human"}:
                person_detections += 1
                frame_has_person = True
        if frame_has_person:
            frames_with_person += 1

    by_class = []
    for label, count in class_counts.most_common():
        scores = class_scores[label]
        by_class.append({
            "label": label,
            "detections": count,
            "frames_present": len(class_frames[label]),
            "mean_confidence": round(sum(scores) / len(scores), 4) if scores else None,
        })

    return {
        "total_frames": len(frames),
        "total_detections": sum(class_counts.values()),
        "classes": by_class,
        "person_detections": person_detections,
        "frames_with_person": frames_with_person,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Detecta pessoas e objetos nos quadros extraídos do vídeo usando PaddleX."
    )
    parser.add_argument(
        "source",
        help="Caminho para relatorio_ocr_video.json ou pasta quadros.",
    )
    parser.add_argument("--output", help="Pasta de saída (padrão: <análise>/deteccao_objetos)")
    parser.add_argument("--device", default="gpu:0", help="Dispositivo PaddleX: gpu:0 ou cpu (padrão: gpu:0)")
    parser.add_argument(
        "--model-dir",
        help="Pasta local extraída do modelo PicoDet-S_infer.tar; evita baixar pesos pela pipeline.",
    )
    parser.add_argument("--threshold", type=float, default=0.35, help="Confiança mínima (0 a 1; padrão: 0.35)")
    parser.add_argument("--interval", type=float, default=0.5, help="Intervalo se a entrada for uma pasta de quadros")
    parser.add_argument("--start", type=float, default=0.0, help="Horário inicial se a entrada for uma pasta")
    parser.add_argument("--limit", type=int, help="Limita a quantidade de quadros para teste")
    parser.add_argument("--no-visuals", action="store_true", help="Não salva quadros com caixas desenhadas")
    args = parser.parse_args()

    try:
        source = Path(args.source).expanduser().resolve()
        if not 0.0 <= args.threshold <= 1.0:
            raise ObjectDetectionError("--threshold precisa estar entre 0 e 1.")
        if args.interval <= 0 or args.start < 0:
            raise ObjectDetectionError("--interval deve ser positivo e --start não pode ser negativo.")
        if args.limit is not None and args.limit < 1:
            raise ObjectDetectionError("--limit precisa ser pelo menos 1.")

        frames, analysis_dir = load_frames(source, args.interval, args.start)
        if args.limit:
            frames = frames[:args.limit]
        output_dir = Path(args.output).expanduser().resolve() if args.output else analysis_dir / "deteccao_objetos"
        output_dir.mkdir(parents=True, exist_ok=True)

        print("\nDETECÇÃO DE PESSOAS E OBJETOS")
        print("-----------------------------")
        print(f"Origem:        {source}")
        print(f"Quadros:       {len(frames)}")
        print(f"Dispositivo:   {args.device}")
        print(f"Confiança:     {args.threshold:.2f}")
        print("Pipeline:      PaddleX object_detection")
        print("Nota: classes e limites dependem do modelo geral selecionado pelo PaddleX.")
        print("A primeira execução pode baixar os pesos oficiais do modelo, que serão armazenados em cache.")

        model_dir = Path(args.model_dir).expanduser().resolve() if args.model_dir else None
        detector = create_detector(args.device, model_dir=model_dir)
        frame_results = process_frames(
            detector,
            frames,
            threshold=args.threshold,
            output_dir=output_dir,
            save_visuals=not args.no_visuals,
        )
        summary = summarize(frame_results)
        report = {
            "analysis_version": "0.4.1",
            "source": str(source),
            "device": args.device,
            "threshold": args.threshold,
            "pipeline": "PaddleX create_model PicoDet-S" if model_dir else "PaddleX object_detection",
            "model_dir": str(model_dir) if model_dir else None,
            "frames": frame_results,
            "summary": summary,
            "limitations": [
                "Detecção geral por classes do modelo; não é um detector aberto para qualquer descrição de produto.",
                "Caixas delimitadoras não são máscaras de recorte; substituição de fundo exige segmentação.",
                "Ausência de detecção não prova que o objeto não esteja presente.",
            ],
        }
        report_path = output_dir / "relatorio_deteccao_objetos.json"
        report_path.write_text(json.dumps(json_safe(report), ensure_ascii=False, indent=2), encoding="utf-8")

        print("\nRESUMO DAS DETECÇÕES")
        print("--------------------")
        print(f"Quadros analisados: {summary['total_frames']}")
        print(f"Objetos detectados: {summary['total_detections']}")
        print(f"Detecções de pessoa: {summary['person_detections']} em {summary['frames_with_person']} quadro(s)")
        if summary["classes"]:
            for item in summary["classes"]:
                print(
                    f"- {item['label']}: {item['detections']} detecção(ões), "
                    f"{item['frames_present']} quadro(s), confiança média {item['mean_confidence']:.3f}"
                )
        else:
            print("Nenhum objeto ultrapassou o limiar de confiança.")

        print("\nDETECÇÃO CONCLUÍDA")
        print("------------------")
        print(f"JSONs:          {output_dir / 'resultados_paddlex'}")
        if not args.no_visuals:
            print(f"Visualizações:  {output_dir / 'visualizacoes_objetos'}")
        print(f"Relatório:      {report_path}")
        return 0

    except (ObjectDetectionError, OSError, ValueError, TypeError) as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
