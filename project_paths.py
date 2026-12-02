#!/usr/bin/env python3
"""Caminhos padronizados do projeto Radar de Afiliados / Editor de Vídeo."""
from __future__ import annotations

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
VIDEOS_ROOT = PROJECT_ROOT / "videos"
VIDEOS_BRUTO = VIDEOS_ROOT / "bruto"
VIDEOS_PROCESSADOS = VIDEOS_ROOT / "processados"
ANALISES_ROOT = PROJECT_ROOT / "analises"
CONFIG_ROOT = PROJECT_ROOT / "config"
LOGS_ROOT = PROJECT_ROOT / "logs"


def safe_stem(value: str) -> str:
    """Produz um nome de pasta compatível com Windows, preservando acentos."""
    result = re.sub(r'[<>:"/\\|?*]+', "_", value).strip().rstrip(".")
    return result or "video_sem_nome"


def ensure_project_dirs() -> dict[str, Path]:
    paths = {
        "root": PROJECT_ROOT,
        "videos": VIDEOS_ROOT,
        "bruto": VIDEOS_BRUTO,
        "processados": VIDEOS_PROCESSADOS,
        "analises": ANALISES_ROOT,
        "config": CONFIG_ROOT,
        "logs": LOGS_ROOT,
    }
    for path in paths.values():
        path.mkdir(parents=True, exist_ok=True)
    return paths


def resolve_video_input(value: str | Path) -> Path:
    """Resolve caminhos absolutos, relativos ao cwd, ao projeto ou a videos/bruto."""
    candidate = Path(value).expanduser()
    if candidate.is_file():
        return candidate.resolve()
    if not candidate.is_absolute():
        options = [PROJECT_ROOT / candidate, VIDEOS_BRUTO / candidate]
        for option in options:
            if option.is_file():
                return option.resolve()
    return candidate.resolve()


def analysis_dir_for(video: str | Path) -> Path:
    video_path = Path(video)
    return ANALISES_ROOT / safe_stem(video_path.stem)


def processed_video_path(video: str | Path, duration: float, suffix: str = "vertical") -> Path:
    video_path = Path(video)
    duration_text = f"{duration:g}"
    return VIDEOS_PROCESSADOS / f"{safe_stem(video_path.stem)}_{suffix}_{duration_text}s.mp4"


def editions_dir_for(video: str | Path) -> Path:
    return analysis_dir_for(video) / "edicoes"


def default_config_path() -> Path | None:
    candidates = [CONFIG_ROOT / "paddleocr_video.json", PROJECT_ROOT / "paddleocr_video.json"]
    return next((path for path in candidates if path.is_file()), None)


def default_analysis_output(video: str | Path) -> Path:
    return analysis_dir_for(video)
