# editor_video.py
"""Editor inicial de vídeos verticais com FFmpeg/FFprobe.

- Analisa o arquivo com FFprobe.
- Extrai um trecho configurável.
- Converte para 9:16 (1080x1920) em 30 fps.
- Tenta NVIDIA NVENC e, se estiver em modo automático, usa libx264 se NVENC falhar.
- Preserva a primeira faixa de áudio, quando existir.
- Salva um relatório JSON da análise e da exportação.

Não usa IA nesta versão: não remove fundos, não altera pessoas e não modifica o produto.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from project_paths import analysis_dir_for, editions_dir_for, processed_video_path, resolve_video_input


@dataclass
class MediaInfo:
    path: str
    format_name: str | None
    duration_seconds: float | None
    file_size_bytes: int | None
    video_codec: str | None
    width: int | None
    height: int | None
    frame_rate: str | None
    pixel_format: str | None
    audio_codec: str | None
    audio_sample_rate: int | None
    audio_channels: int | None
    audio_streams: int
    subtitle_streams: int
    video_streams: int


class ToolError(RuntimeError):
    pass


DEFAULT_TEXT_BACKGROUND_BLUR_SIGMA = 12


def run_command(command: list[str], *, timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    """Executa um processo sem usar shell, seguro para caminhos com espaços."""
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
        raise ToolError(f"Executável não encontrado: {command[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"Tempo limite excedido ao executar: {command[0]}") from exc


def require_tools() -> tuple[str, str]:
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    missing = []
    if not ffmpeg:
        missing.append("ffmpeg.exe")
    if not ffprobe:
        missing.append("ffprobe.exe")
    if missing:
        raise ToolError(
            "Não encontrei " + " e ".join(missing) +
            " no PATH. Adicione a pasta que contém os executáveis ao PATH e abra um CMD/PowerShell novo."
        )
    return ffmpeg, ffprobe


def probe_media(ffprobe: str, input_path: Path) -> tuple[MediaInfo, dict[str, Any]]:
    command = [
        ffprobe, "-v", "error", "-show_entries",
        "format=format_name,duration,size:"
        "stream=index,codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate,pix_fmt,sample_rate,channels",
        "-of", "json", str(input_path),
    ]
    result = run_command(command, timeout=60)
    if result.returncode != 0:
        raise ToolError(result.stderr.strip() or "FFprobe não conseguiu analisar o arquivo.")
    try:
        raw = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ToolError("FFprobe retornou JSON inválido.") from exc

    streams = raw.get("streams", [])
    videos = [stream for stream in streams if stream.get("codec_type") == "video"]
    audios = [stream for stream in streams if stream.get("codec_type") == "audio"]
    subtitles = [stream for stream in streams if stream.get("codec_type") == "subtitle"]
    if not videos:
        raise ToolError("O arquivo não contém uma faixa de vídeo.")

    video = videos[0]
    audio = audios[0] if audios else {}
    fmt = raw.get("format", {})

    def to_int(value: Any) -> int | None:
        try:
            return int(value) if value not in (None, "") else None
        except (TypeError, ValueError):
            return None

    try:
        duration = float(fmt.get("duration"))
    except (TypeError, ValueError):
        duration = None
    size = to_int(fmt.get("size"))
    fps = video.get("avg_frame_rate") or video.get("r_frame_rate")
    if fps in (None, "0/0"):
        fps = None

    info = MediaInfo(
        path=str(input_path),
        format_name=fmt.get("format_name"),
        duration_seconds=duration,
        file_size_bytes=size,
        video_codec=video.get("codec_name"),
        width=to_int(video.get("width")),
        height=to_int(video.get("height")),
        frame_rate=fps,
        pixel_format=video.get("pix_fmt"),
        audio_codec=audio.get("codec_name"),
        audio_sample_rate=to_int(audio.get("sample_rate")),
        audio_channels=to_int(audio.get("channels")),
        audio_streams=len(audios),
        subtitle_streams=len(subtitles),
        video_streams=len(videos),
    )
    return info, raw


def available_encoders(ffmpeg: str) -> set[str]:
    result = run_command([ffmpeg, "-hide_banner", "-encoders"], timeout=60)
    if result.returncode != 0:
        raise ToolError(result.stderr.strip() or "Não foi possível consultar os codificadores do FFmpeg.")
    text = result.stdout + "\n" + result.stderr
    return {name for name in ("h264_nvenc", "hevc_nvenc", "av1_nvenc", "libx264") if name in text}


def build_video_filter(fit: str, look: str, seconds: float, fade: bool) -> tuple[str, str | None]:
    """Retorna (vf, filter_complex). Em fit=blur, usa filter_complex."""
    if fit == "crop":
        base = (
            "scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,"
            "crop=1080:1920,setsar=1,fps=30"
        )
        vf = base
        complex_filter = None
    elif fit == "contain":
        vf = (
            "scale=1080:1920:force_original_aspect_ratio=decrease:flags=lanczos,"
            "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps=30"
        )
        complex_filter = None
    else:  # blur
        complex_filter = (
            "[0:v:0]split=2[bg][fg];"
            "[bg]scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,"
            "crop=1080:1920,boxblur=24:12[bgblur];"
            "[fg]scale=1080:1920:force_original_aspect_ratio=decrease:flags=lanczos[fgfit];"
            "[bgblur][fgfit]overlay=(W-w)/2:(H-h)/2,setsar=1,fps=30[v0]"
        )
        vf = ""

    post_filters: list[str] = []
    if look == "leve":
        post_filters.extend(["eq=contrast=1.025:saturation=1.035", "unsharp=5:5:0.20:3:3:0.0"])
    if fade:
        fade_out_start = max(0.0, seconds - 0.35)
        post_filters.extend(["fade=t=in:st=0:d=0.20", f"fade=t=out:st={fade_out_start:.3f}:d=0.35"])

    if post_filters:
        if complex_filter:
            complex_filter = complex_filter.replace(
                "[bgblur][fgfit]overlay=(W-w)/2:(H-h)/2,setsar=1,fps=30[v0]",
                "[bgblur][fgfit]overlay=(W-w)/2:(H-h)/2,setsar=1,fps=30," + ",".join(post_filters) + "[v0]",
            )
        else:
            vf = ",".join([vf, *post_filters])
    return vf, complex_filter


def encode_video(
    ffmpeg: str,
    input_path: Path,
    temp_output: Path,
    *,
    start: float,
    seconds: float,
    has_audio: bool,
    fit: str,
    look: str,
    fade: bool,
    encoder: str,
) -> None:
    vf, filter_complex = build_video_filter(fit, look, seconds, fade)
    command = [ffmpeg, "-hide_banner", "-y", "-ss", f"{start:.3f}", "-i", str(input_path), "-t", f"{seconds:.3f}"]

    if filter_complex:
        command += ["-filter_complex", filter_complex, "-map", "[v0]"]
    else:
        command += ["-vf", vf, "-map", "0:v:0"]

    if has_audio:
        command += ["-map", "0:a:0?", "-af", "aresample=48000"]
        if fade:
            audio_fade_out_start = max(0.0, seconds - 0.45)
            command[-1] += f",afade=t=in:st=0:d=0.20,afade=t=out:st={audio_fade_out_start:.3f}:d=0.45"
        command += ["-c:a", "aac", "-b:a", "160k"]
    else:
        command += ["-an"]

    if encoder == "nvenc":
        command += ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", "21", "-b:v", "0"]
    elif encoder == "cpu":
        command += ["-c:v", "libx264", "-preset", "medium", "-crf", "20"]
    else:
        raise ValueError(f"Codificador interno desconhecido: {encoder}")

    command += [
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-max_muxing_queue_size", "1024", str(temp_output)
    ]
    result = run_command(command, timeout=60 * 20)
    if result.returncode != 0:
        details = result.stderr.strip() or result.stdout.strip() or "Erro desconhecido do FFmpeg."
        raise ToolError(details[-6000:])
    if not temp_output.is_file() or temp_output.stat().st_size == 0:
        raise ToolError("O FFmpeg terminou sem gerar um arquivo de saída válido.")


def print_info(info: MediaInfo) -> None:
    print("\nANÁLISE DO VÍDEO")
    print("----------------")
    print(f"Arquivo:       {info.path}")
    print(f"Formato:       {info.format_name or 'desconhecido'}")
    print(f"Duração:       {info.duration_seconds:.3f} s" if info.duration_seconds is not None else "Duração:       desconhecida")
    print(f"Tamanho:       {info.width} x {info.height}" if info.width and info.height else "Tamanho:       desconhecido")
    print(f"FPS:           {info.frame_rate or 'desconhecido'}")
    print(f"Vídeo:         {info.video_codec or 'desconhecido'} ({info.pixel_format or 'pixel format desconhecido'})")
    if info.audio_streams:
        print(f"Áudio:         {info.audio_codec or 'desconhecido'} | {info.audio_sample_rate or '?'} Hz | {info.audio_channels or '?'} canais")
    else:
        print("Áudio:         não encontrado")
    print(f"Faixas:        {info.video_streams} vídeo(s), {info.audio_streams} áudio(s), {info.subtitle_streams} legenda(s)")


def command_info(args: argparse.Namespace) -> int:
    ffmpeg, ffprobe = require_tools()
    input_path = resolve_video_input(args.input)
    if not input_path.is_file():
        raise ToolError(f"Arquivo não encontrado: {input_path}")
    info, raw = probe_media(ffprobe, input_path)
    print_info(info)
    if args.json:
        output = Path(args.json).expanduser().resolve() if isinstance(args.json, str) else analysis_dir_for(input_path) / "metadata" / "ffprobe_info.json"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps({"media": asdict(info), "ffprobe": raw}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nRelatório JSON: {output}")
    return 0


def command_edit(args: argparse.Namespace) -> int:
    ffmpeg, ffprobe = require_tools()
    input_path = resolve_video_input(args.input)
    if not input_path.is_file():
        raise ToolError(f"Arquivo não encontrado: {input_path}")
    if args.duration <= 0:
        raise ToolError("--duration precisa ser maior que zero.")
    if args.start < 0:
        raise ToolError("--start não pode ser negativo.")

    info, raw_input = probe_media(ffprobe, input_path)
    print_info(info)
    if info.duration_seconds is None or info.duration_seconds <= 0:
        raise ToolError("Não foi possível determinar a duração do vídeo.")
    if args.start >= info.duration_seconds:
        raise ToolError("O ponto inicial está depois do fim do vídeo.")

    actual_seconds = min(args.duration, info.duration_seconds - args.start)
    if actual_seconds < args.duration:
        print(f"\nAviso: só existem {actual_seconds:.2f}s a partir do ponto inicial escolhido.")

    output_path = Path(args.output).expanduser().resolve() if args.output else processed_video_path(input_path, actual_seconds)
    if output_path == input_path:
        raise ToolError("O arquivo de saída não pode substituir o vídeo original.")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp_output = output_path.with_name(output_path.stem + ".tmp" + output_path.suffix)
    if temp_output.exists():
        temp_output.unlink()

    encoders = available_encoders(ffmpeg)
    chosen_encoder: str
    if args.encoder == "cpu":
        chosen_encoder = "cpu"
    elif args.encoder == "nvenc":
        if "h264_nvenc" not in encoders:
            raise ToolError("Esta compilação do FFmpeg não lista h264_nvenc.")
        chosen_encoder = "nvenc"
    else:
        chosen_encoder = "nvenc" if "h264_nvenc" in encoders else "cpu"

    print(f"\nExportando {actual_seconds:.2f}s em 1080x1920 / 30 FPS...")
    try:
        try:
            print("Codificador: NVIDIA NVENC" if chosen_encoder == "nvenc" else "Codificador: CPU (libx264)")
            encode_video(
                ffmpeg, input_path, temp_output,
                start=args.start, seconds=actual_seconds, has_audio=info.audio_streams > 0,
                fit=args.fit, look=args.look, fade=not args.no_fade, encoder=chosen_encoder,
            )
        except ToolError as exc:
            if chosen_encoder != "nvenc" or args.encoder != "auto":
                raise
            print("\nAviso: NVENC foi listado, mas falhou ao codificar. Tentando CPU (libx264).")
            print(f"Detalhe NVENC: {str(exc)[-1200:]}")
            if temp_output.exists():
                temp_output.unlink()
            chosen_encoder = "cpu"
            encode_video(
                ffmpeg, input_path, temp_output,
                start=args.start, seconds=actual_seconds, has_audio=info.audio_streams > 0,
                fit=args.fit, look=args.look, fade=not args.no_fade, encoder="cpu",
            )

        # Valida o arquivo antes de substituir o destino final.
        output_info, raw_output = probe_media(ffprobe, temp_output)
        if not output_info.width or not output_info.height:
            raise ToolError("O arquivo de saída não passou na validação do FFprobe.")
        temp_output.replace(output_path)

        report_path = Path(args.report).expanduser().resolve() if args.report else editions_dir_for(input_path) / f"{output_path.stem}_relatorio.json"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report = {
            "input": asdict(info),
            "output": asdict(output_info),
            "settings": {
                "start_seconds": args.start,
                "duration_seconds_requested": args.duration,
                "duration_seconds_exported": actual_seconds,
                "resolution": "1080x1920",
                "fps": 30,
                "fit": args.fit,
                "look": args.look,
                "fade": not args.no_fade,
                "encoder": "h264_nvenc" if chosen_encoder == "nvenc" else "libx264",
            },
            "ffprobe_output": raw_output,
        }
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

        print("\nEDIÇÃO CONCLUÍDA")
        print("----------------")
        print(f"Vídeo:       {output_path}")
        print(f"Duração:     {output_info.duration_seconds or actual_seconds:.2f} s")
        print(f"Resolução:   {output_info.width} x {output_info.height}")
        print(f"Codificador: {'NVIDIA NVENC' if chosen_encoder == 'nvenc' else 'CPU / libx264'}")
        print(f"Áudio:       {'preservado e convertido para AAC' if info.audio_streams else 'não havia áudio'}")
        print(f"Relatório:   {report_path}")
        print("\nNota: esta versão não substitui fundo nem altera pessoas/objetos; faz apenas edição convencional.")
        if info.width and info.width < 1080:
            print("Aviso: o vídeo original tem menos de 1080 pixels de largura; ampliar não recupera detalhes perdidos.")
        return 0
    finally:
        if temp_output.exists():
            try:
                temp_output.unlink()
            except OSError:
                pass


def command_apply_overlay(args: argparse.Namespace) -> int:
    """Aplica textos e, quando há máscara, blur de fundo dinâmico ao vídeo.

    Requisitos honrados (conforme spec do preparar_substituicao.py):
    - Preserva o áudio original (copia o stream quando possível).
    - Não altera velocidade, duração, cortes, zoom ou enquadramento.
    - Não aplica inpainting nem reconstrução de fundo.
    - A sobreposição deve ter a mesma resolução do vídeo (regenerada se necessário).
    """
    ffmpeg, ffprobe = require_tools()
    input_path = resolve_video_input(args.input)
    if not input_path.is_file():
        raise ToolError(f"Arquivo não encontrado: {input_path}")
    overlay_path = Path(args.overlay).expanduser().resolve()
    if not overlay_path.is_file():
        raise ToolError(f"Sobreposição PNG não encontrada: {overlay_path}")
    if args.blur_mask:
        blur_mask_path = Path(args.blur_mask).expanduser().resolve()
        if not blur_mask_path.is_file():
            raise ToolError(f"Máscara de blur não encontrada: {blur_mask_path}")
    else:
        companion_mask = overlay_path.with_name("mascara_blur_textos.png")
        blur_mask_path = companion_mask if companion_mask.is_file() else None

    info, _ = probe_media(ffprobe, input_path)
    if not info.width or not info.height:
        raise ToolError("Não foi possível ler as dimensões do vídeo.")
    print_info(info)

    # Valida dimensões da sobreposição.
    from PIL import Image as PILImage
    with PILImage.open(overlay_path) as overlay_img:
        ov_w, ov_h = overlay_img.size
    scale_overlay = (ov_w, ov_h) != (info.width, info.height)
    if scale_overlay:
        print(
            f"Aviso: sobreposição ({ov_w}x{ov_h}) difere do vídeo "
            f"({info.width}x{info.height}). Será redimensionada via FFmpeg scale."
        )
    if blur_mask_path is not None:
        print(f"Máscara de blur:       {blur_mask_path}")
        with PILImage.open(blur_mask_path) as mask_img:
            if mask_img.size != (info.width, info.height):
                print(
                    f"Aviso: máscara de blur ({mask_img.width}x{mask_img.height}) "
                    f"difere do vídeo ({info.width}x{info.height}); será redimensionada."
                )
    scale_filter = build_text_overlay_filter(
        info.width,
        info.height,
        scale_overlay=scale_overlay,
        use_blur_mask=blur_mask_path is not None,
    )

    output_path = Path(args.output).expanduser().resolve() if args.output else editions_dir_for(input_path) / f"{input_path.stem}_com_substituicao.mp4"
    if output_path == input_path:
        raise ToolError("O arquivo de saída não pode substituir o vídeo original.")
    output_path.parent.mkdir(parents=True, exist_ok=True)

    encoders = available_encoders(ffmpeg)
    chosen_encoder: str
    if args.encoder == "cpu":
        chosen_encoder = "cpu"
    elif args.encoder == "nvenc":
        if "h264_nvenc" not in encoders:
            raise ToolError("Esta compilação do FFmpeg não lista h264_nvenc.")
        chosen_encoder = "nvenc"
    else:
        chosen_encoder = "nvenc" if "h264_nvenc" in encoders else "cpu"

    # Comando FFmpeg: overlay preserva tudo do vídeo original.
    # - Sem -ss, -t, filtros de escala no vídeo, fade, etc.
    # - map 0:a? copia áudio; map [v] usa o vídeo com overlay.
    command = [ffmpeg, "-hide_banner", "-y", "-i", str(input_path), "-i", str(overlay_path)]
    if blur_mask_path is not None:
        command += ["-loop", "1", "-i", str(blur_mask_path)]
    command += ["-filter_complex", scale_filter, "-map", "[v]", "-map", "0:a?"]
    command += ["-c:a", "copy"]
    if chosen_encoder == "nvenc":
        command += ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", "21", "-b:v", "0"]
    else:
        command += ["-c:v", "libx264", "-preset", "medium", "-crf", "20"]
    command += ["-pix_fmt", "yuv420p", "-movflags", "+faststart"]
    if blur_mask_path is not None and info.duration_seconds:
        command += ["-t", f"{info.duration_seconds:.6f}"]
    command.append(str(output_path))

    print(f"\nAplicando sobreposição: {overlay_path}")
    print("Blur de fundo:         " + ("ativado" if blur_mask_path else "desativado"))
    print(f"Saída:                  {output_path}")
    print("Codificador:            " + ("NVIDIA NVENC" if chosen_encoder == "nvenc" else "CPU (libx264)"))
    result = run_command(command, timeout=60 * 30)
    if result.returncode != 0:
        raise ToolError(result.stderr.strip()[-6000:] or "Erro desconhecido do FFmpeg.")
    if not output_path.is_file() or output_path.stat().st_size == 0:
        raise ToolError("O FFmpeg terminou sem gerar um arquivo válido.")

    output_info, _ = probe_media(ffprobe, output_path)
    print("\nSUBSTITUIÇÃO APLICADA")
    print("---------------------")
    print(f"Vídeo:       {output_path}")
    print(f"Duração:     {output_info.duration_seconds or info.duration_seconds:.2f} s")
    print(f"Resolução:   {output_info.width} x {output_info.height}")
    print(f"Áudio:       {'preservado (stream copy)' if info.audio_streams else 'não havia áudio'}")
    print("Observação:  áudio, velocidade, duração, cortes e enquadramento preservados.")
    return 0


def build_text_overlay_filter(
    width: int,
    height: int,
    *,
    scale_overlay: bool,
    use_blur_mask: bool,
) -> str:
    """Monta o filtergraph; o blur usa o próprio quadro de vídeo em cada frame."""
    overlay_input = (
        f"[1:v]scale={width}:{height}[ov];"
        if scale_overlay
        else "[1:v]null[ov];"
    )
    if not use_blur_mask:
        return f"{overlay_input}[0:v][ov]overlay=0:0[v]"

    return (
        f"[0:v]format=yuv420p,split=2[base][blur_source];"
        f"[blur_source]gblur=sigma={DEFAULT_TEXT_BACKGROUND_BLUR_SIGMA}[blurred];"
        f"[2:v]scale={width}:{height},format=yuv420p[mask];"
        f"[base][blurred][mask]maskedmerge[blurred_background];"
        f"{overlay_input}[blurred_background][ov]overlay=0:0:format=auto[v]"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Editor inicial de vídeos para afiliados: FFprobe + FFmpeg + NVENC.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    info_parser = subparsers.add_parser("info", help="Analisa um vídeo com FFprobe.")
    info_parser.add_argument("input", help="Caminho do vídeo")
    info_parser.add_argument("--json", nargs="?", const=True, help="Salva relatório JSON (opcionalmente informe o caminho).")
    info_parser.set_defaults(func=command_info)

    edit_parser = subparsers.add_parser("editar", help="Gera vídeo vertical de duração configurável.")
    edit_parser.add_argument("input", help="Caminho do vídeo original")
    edit_parser.add_argument("-o", "--output", help="Caminho do MP4 de saída")
    edit_parser.add_argument("--duration", type=float, default=10.0, help="Duração desejada em segundos")
    edit_parser.add_argument("--start", type=float, default=0.0, help="Ponto inicial do trecho em segundos")
    edit_parser.add_argument("--fit", choices=("crop", "contain", "blur"), default="crop", help="Como adaptar o vídeo ao 9:16")
    edit_parser.add_argument("--look", choices=("original", "leve"), default="original", help="Manter cores ou aplicar ajuste leve")
    edit_parser.add_argument("--encoder", choices=("auto", "nvenc", "cpu"), default="auto", help="Codificador de vídeo")
    edit_parser.add_argument("--no-fade", action="store_true", help="Desativa fades de entrada/saída")
    edit_parser.add_argument("--report", help="Caminho do relatório JSON")
    edit_parser.set_defaults(func=command_edit)

    # NOVO: subcomando para aplicar sobreposição de textos substitutos.
    overlay_parser = subparsers.add_parser(
        "sobrepor-textos",
        help="Aplica uma sobreposição PNG (gerada por preparar_substituicao.py) ao vídeo, "
             "preservando áudio, duração e enquadramento.",
    )
    overlay_parser.add_argument("input", help="Caminho do vídeo original")
    overlay_parser.add_argument("overlay", help="Caminho do PNG transparente com as substituições")
    overlay_parser.add_argument(
        "--blur-mask",
        help="Máscara de blur (por padrão, procura mascara_blur_textos.png ao lado do overlay)",
    )
    overlay_parser.add_argument("-o", "--output", help="Caminho do MP4 de saída")
    overlay_parser.add_argument("--encoder", choices=("auto", "nvenc", "cpu"), default="auto", help="Codificador de vídeo")
    overlay_parser.set_defaults(func=command_apply_overlay)

    analyze_parser = subparsers.add_parser(
        "analisar", help="Extrai quadros e reconhece textos com PaddleOCR-VL 1.6."
    )
    analyze_parser.add_argument("input", help="Caminho do vídeo")
    analyze_parser.add_argument("-o", "--output", help="Pasta de saída")
    analyze_parser.add_argument("--config", help="JSON do PaddleOCR; pode ser o config.json original")
    analyze_parser.add_argument("--start", type=float, default=0.0, help="Início da análise em segundos")
    analyze_parser.add_argument("--duration", type=float, help="Duração a analisar; padrão: até o fim")
    analyze_parser.add_argument("--interval", type=float, default=0.5, help="Intervalo entre quadros em segundos")
    analyze_parser.add_argument("--max-frames", type=int, default=40, help="Limite de quadros extraídos")
    analyze_parser.add_argument("--batch-size", type=int, default=1, help="Quadros por chamada do PaddleOCR-VL")
    analyze_parser.add_argument("--direct-ocr", action="store_true", help="Desativa layout detection para ativar prompt_label=ocr")
    analyze_parser.add_argument("--no-visuals", action="store_true", help="Não salva imagens de visualização do PaddleOCR")
    analyze_parser.add_argument("--show-frame-detections", action="store_true", help="Mostra também cada ocorrência de texto em cada quadro")

    def run_video_analysis(args: argparse.Namespace) -> int:
        # Importação tardia: os comandos info/editar continuam funcionando
        # mesmo em ambientes Python onde PaddleOCR-VL não está instalado.
        from analisar_video import command_analyze
        return command_analyze(args)

    analyze_parser.set_defaults(func=run_video_analysis)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return args.func(args)
    except (ToolError, OSError, ValueError) as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
