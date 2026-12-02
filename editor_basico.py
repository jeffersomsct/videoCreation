#!/usr/bin/env python3
"""Editor básico de vídeos verticais para testes do Radar de Afiliados.

Requer FFmpeg e FFprobe disponíveis no PATH.
Gera um MP4 vertical, recortado para a duração solicitada, com ajuste leve de imagem
 e uma faixa inferior opaca para texto promocional configurável.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path


def run_json(command: list[str]) -> dict:
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "Falha ao consultar o arquivo de vídeo.")
    return json.loads(result.stdout)


def escape_filter_value(value: str) -> str:
    """Escapa texto para uso dentro de valores entre aspas simples no filtro FFmpeg."""
    return (value.replace("\\", "\\\\")
                 .replace("'", "\\'")
                 .replace(":", "\\:")
                 .replace(",", "\\,")
                 .replace("%", "\\%"))


def choose_fonts() -> tuple[Path, Path]:
    candidates = [
        (Path("C:/Windows/Fonts/arialbd.ttf"), Path("C:/Windows/Fonts/arial.ttf")),
        (Path("C:/Windows/Fonts/segoeuib.ttf"), Path("C:/Windows/Fonts/segoeui.ttf")),
        (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
         Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")),
    ]
    for bold, regular in candidates:
        if bold.is_file() and regular.is_file():
            return bold, regular
    raise FileNotFoundError(
        "Não encontrei fontes compatíveis. No Windows, verifique C:\\Windows\\Fonts; "
        "no Linux, instale DejaVu Sans."
    )


def probe_media(ffprobe: str, input_path: Path) -> tuple[float, bool]:
    info = run_json([
        ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(input_path)
    ])
    duration = float(info.get("format", {}).get("duration", 0))
    has_audio = any(s.get("codec_type") == "audio" for s in info.get("streams", []))
    if duration <= 0:
        raise ValueError("Não foi possível determinar a duração do vídeo.")
    return duration, has_audio


def main() -> int:
    parser = argparse.ArgumentParser(description="Cria uma edição vertical simples com título e faixa inferior.")
    parser.add_argument("--input", required=True, help="Caminho do vídeo original")
    parser.add_argument("--output", help="Caminho do MP4 final (opcional)")
    parser.add_argument("--seconds", type=float, default=10.0, help="Duração do trecho em segundos (padrão: 10)")
    parser.add_argument("--title", default="CORTINA DE LUZES", help="Título exibido no vídeo")
    parser.add_argument("--subtitle", default="Um detalhe que transforma o ambiente", help="Texto secundário")
    parser.add_argument("--tag", default="ILUMINAÇÃO DECORATIVA", help="Etiqueta inferior")
    args = parser.parse_args()

    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        print("Erro: FFmpeg e FFprobe precisam estar instalados e disponíveis no PATH.", file=sys.stderr)
        return 2

    input_path = Path(args.input).expanduser().resolve()
    if not input_path.is_file():
        print(f"Erro: arquivo não encontrado: {input_path}", file=sys.stderr)
        return 2
    if args.seconds <= 0:
        print("Erro: --seconds precisa ser maior que zero.", file=sys.stderr)
        return 2

    output_path = Path(args.output).expanduser().resolve() if args.output else input_path.with_name(
        f"{input_path.stem}_editado_{int(args.seconds)}s.mp4"
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        duration, has_audio = probe_media(ffprobe, input_path)
        actual_seconds = min(args.seconds, duration)
        if duration < args.seconds:
            print(f"Aviso: o vídeo tem apenas {duration:.2f}s; será usado esse tempo.")
        bold_font, regular_font = choose_fonts()

        bold_file = escape_filter_value(bold_font.as_posix())
        regular_file = escape_filter_value(regular_font.as_posix())
        title = escape_filter_value(args.title)
        subtitle = escape_filter_value(args.subtitle)
        tag = escape_filter_value(args.tag)

        video_filter = (
            "scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,"
            "crop=1080:1920,setsar=1,"
            "eq=contrast=1.035:saturation=1.08:brightness=0.005,"
            "unsharp=5:5:0.25:3:3:0.0,"
            "drawbox=x=0:y=1280:w=iw:h=640:color=0x07111f@1.0:t=fill,"
            "drawbox=x=92:y=1385:w=115:h=8:color=0xf2b75b@1:t=fill,"
            f"drawtext=fontfile='{bold_file}':text='{title}':fontcolor=white:fontsize=58:x=(w-text_w)/2:y=1460,"
            f"drawtext=fontfile='{regular_file}':text='{subtitle}':fontcolor=white@0.94:fontsize=37:x=(w-text_w)/2:y=1555,"
            f"drawtext=fontfile='{bold_file}':text='{tag}':fontcolor=0xf2b75b:fontsize=25:x=(w-text_w)/2:y=1645,"
            "fade=t=in:st=0:d=0.25,"
            f"fade=t=out:st={max(0, actual_seconds - 0.45):.3f}:d=0.45"
        )

        command = [
            ffmpeg, "-y", "-i", str(input_path), "-t", f"{actual_seconds:.3f}",
            "-map", "0:v:0", "-vf", video_filter,
            "-c:v", "libx264", "-preset", "medium", "-crf", "19",
            "-pix_fmt", "yuv420p", "-r", "30",
        ]
        if has_audio:
            command += [
                "-map", "0:a:0", "-af",
                f"afade=t=in:st=0:d=0.25,afade=t=out:st={max(0, actual_seconds - 0.55):.3f}:d=0.55",
                "-c:a", "aac", "-b:a", "160k",
            ]
        command += ["-movflags", "+faststart", str(output_path)]

        subprocess.run(command, check=True)
        print(f"Vídeo criado: {output_path}")
        print(f"Duração: {actual_seconds:.2f}s | Resolução: 1080x1920 | Áudio original: {'mantido' if has_audio else 'não havia áudio'}")
        print("Observação: a ampliação para 1080x1920 não recupera detalhes que não existiam no vídeo original.")
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"Erro ao editar o vídeo: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
