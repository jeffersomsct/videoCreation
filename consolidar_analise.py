#!/usr/bin/env python3
"""Une os relatórios de OCR, GroundingDINO, PicoDet e mudanças de cena."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


class ConsolidationError(RuntimeError):
    pass


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConsolidationError(f"Não foi possível ler {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ConsolidationError(f"O arquivo não contém um objeto JSON: {path}")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description="Consolida OCR, detectores e cenas em um relatório do vídeo.")
    parser.add_argument("ocr", help="relatorio_ocr_video.json")
    parser.add_argument("--grounding", help="relatorio_groundingdino.json")
    parser.add_argument("--picodet", help="relatorio_deteccao_objetos.json")
    parser.add_argument("--scenes", help="relatório JSON produzido por detectar_cenas.py")
    parser.add_argument("--output", help="Caminho do relatório consolidado")
    args = parser.parse_args()
    try:
        ocr_path = Path(args.ocr).expanduser().resolve()
        ocr = read_json(ocr_path)
        grounding = read_json(Path(args.grounding).expanduser().resolve()) if args.grounding else None
        picodet = read_json(Path(args.picodet).expanduser().resolve()) if args.picodet else None
        scenes = read_json(Path(args.scenes).expanduser().resolve()) if args.scenes else None

        frames_by_name: dict[str, dict[str, Any]] = {}
        for frame in ocr.get("frames", []):
            if isinstance(frame, dict) and frame.get("frame"):
                frames_by_name[str(frame["frame"])] = {
                    "frame": str(frame["frame"]),
                    "time_seconds": frame.get("time_seconds"),
                    "text_blocks": frame.get("text_blocks", []),
                    "detections_groundingdino": [],
                    "detections_picodet": [],
                }

        def merge_detector(report: dict[str, Any] | None, key: str) -> None:
            if not report:
                return
            for frame in report.get("frames", []):
                if not isinstance(frame, dict) or not frame.get("frame"):
                    continue
                name = str(frame["frame"])
                target = frames_by_name.setdefault(name, {
                    "frame": name,
                    "time_seconds": frame.get("time_seconds"),
                    "text_blocks": [],
                    "detections_groundingdino": [],
                    "detections_picodet": [],
                })
                target[key] = frame.get("detections", [])

        merge_detector(grounding, "detections_groundingdino")
        merge_detector(picodet, "detections_picodet")
        frames = sorted(frames_by_name.values(), key=lambda x: (float(x.get("time_seconds") or 0.0), x["frame"]))

        text_segments = ocr.get("text_segments", [])
        report = {
            "analysis_version": "0.5.0",
            "video": ocr.get("video"),
            "sampling": ocr.get("sampling"),
            "frames": frames,
            "text_segments": text_segments,
            "groundingdino_tracks": grounding.get("tracks", []) if grounding else [],
            "groundingdino_summary": grounding.get("summary") if grounding else None,
            "picodet_summary": picodet.get("summary") if picodet else None,
            "scene_analysis": scenes,
            "sources": {
                "ocr": str(ocr_path),
                "groundingdino": args.grounding,
                "picodet": args.picodet,
                "scenes": args.scenes,
            },
            "limitations": [
                "O relatório consolida os resultados fornecidos; não executa inferência por si só.",
                "GroundingDINO localiza categorias descritas no prompt, mas não segmenta os pixels do objeto.",
                "Rastreamento é uma associação heurística entre caixas, não reidentificação robusta.",
                "Detecção ausente em quadros amostrados não prova ausência durante todo o vídeo.",
            ],
        }
        output = Path(args.output).expanduser().resolve() if args.output else ocr_path.parent / "relatorio_analise_completa.json"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

        total_text = len(text_segments)
        total_ground = sum(len(f.get("detections_groundingdino", [])) for f in frames)
        total_picodet = sum(len(f.get("detections_picodet", [])) for f in frames)
        print("\nANÁLISE CONSOLIDADA")
        print("-------------------")
        print(f"Quadros:                {len(frames)}")
        print(f"Segmentos de texto:    {total_text}")
        print(f"Detecções GroundingDINO: {total_ground}")
        print(f"Detecções PicoDet:     {total_picodet}")
        if scenes:
            print(f"Cortes de cena:        {len(scenes.get('cut_times_seconds', []))}")
        print(f"Relatório:             {output}")
        return 0
    except (ConsolidationError, OSError, ValueError, TypeError) as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
