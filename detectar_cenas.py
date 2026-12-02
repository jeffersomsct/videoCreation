#!/usr/bin/env python3
"""Detecta cortes/mudanças de cena com o filtro scene do FFmpeg."""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from project_paths import analysis_dir_for, resolve_video_input


class SceneDetectionError(RuntimeError):
    pass


def parse_showinfo_times(log: str) -> list[float]:
    times: list[float] = []
    for match in re.finditer(r"pts_time:([0-9]+(?:\.[0-9]+)?)", log):
        value = float(match.group(1))
        if not times or abs(value - times[-1]) > 1e-4:
            times.append(value)
    return times


def detect_scenes(video: Path, ffmpeg: str, threshold: float) -> dict[str, Any]:
    command = [
        ffmpeg, "-hide_banner", "-i", str(video),
        "-vf", f"select='gt(scene,{threshold:.4f})',showinfo",
        "-an", "-f", "null", "-",
    ]
    completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    combined = completed.stderr + "\n" + completed.stdout
    # FFmpeg pode retornar código diferente de zero para streams incompletos; se produziu timestamps,
    # preservamos os resultados e registramos a mensagem.
    times = parse_showinfo_times(combined)
    if completed.returncode != 0 and not times:
        raise SceneDetectionError(f"FFmpeg falhou ao detectar cenas: {combined[-3000:]}")
    return {"cut_times_seconds": times, "threshold": threshold, "return_code": completed.returncode}


def main() -> int:
    parser = argparse.ArgumentParser(description="Detecta mudanças de cena/cortes usando FFmpeg.")
    parser.add_argument("video")
    parser.add_argument("--threshold", type=float, default=0.30, help="Sensibilidade scene: valores menores detectam mais mudanças")
    parser.add_argument("--output", help="JSON de saída")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    args = parser.parse_args()
    try:
        video = resolve_video_input(args.video)
        if not video.is_file():
            raise SceneDetectionError(f"Vídeo não encontrado: {video}")
        if not 0.0 <= args.threshold <= 1.0:
            raise SceneDetectionError("--threshold deve estar entre 0 e 1.")
        ffmpeg = shutil.which(args.ffmpeg) if not Path(args.ffmpeg).is_file() else args.ffmpeg
        if not ffmpeg:
            raise SceneDetectionError("FFmpeg não foi encontrado no PATH. Verifique a instalação.")

        print("\nDETECÇÃO DE MUDANÇAS DE CENA")
        print("----------------------------")
        print(f"Vídeo:      {video}")
        print(f"Threshold:  {args.threshold:.2f}")
        print("Método:     FFmpeg select(scene)")
        result = detect_scenes(video, ffmpeg, args.threshold)
        cuts = result["cut_times_seconds"]
        result.update({"video": str(video), "detector": "ffmpeg_scene_score"})
        ffprobe = shutil.which(args.ffprobe) if not Path(args.ffprobe).is_file() else args.ffprobe
        if not ffprobe:
            raise SceneDetectionError("FFprobe não foi encontrado no PATH. Verifique a instalação.")
        duration_result = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(video)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
        )
        try:
            duration = float(duration_result.stdout.strip()) if duration_result.returncode == 0 else None
        except ValueError:
            duration = None
        result["duration_seconds"] = duration
        boundaries = [0.0] + [t for t in cuts if t > 0] + ([duration] if duration is not None else [])
        scenes = []
        for start, end in zip(boundaries, boundaries[1:]):
            if end > start:
                scenes.append({"scene_id": len(scenes) + 1, "start_seconds": round(start, 3), "end_seconds": round(end, 3), "duration_seconds": round(end - start, 3)})
        result["scenes"] = scenes

        output = Path(args.output).expanduser().resolve() if args.output else analysis_dir_for(video) / "relatorio_cenas.json"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Cortes detectados: {len(cuts)}")
        for index, cut in enumerate(cuts, start=1):
            print(f"  {index:02d}. {cut:.3f}s")
        print(f"Cenas estimadas:   {len(scenes)}")
        print(f"Relatório:         {output}")
        return 0
    except (SceneDetectionError, OSError, ValueError) as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
