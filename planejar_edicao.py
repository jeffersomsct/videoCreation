#!/usr/bin/env python3
"""Gera um plano de edição com Ollama a partir do relatório consolidado do vídeo.

Este módulo apenas propõe a edição. Não executa FFmpeg nem altera vídeos.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
DEFAULT_MODEL = "qwen2.5-coder:7b"


class PlanningError(RuntimeError):
    """Erro esperado na leitura, comunicação com Ollama ou validação do plano."""


PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "video_assessment": {"type": "string"},
        "creative_direction": {"type": "string"},
        "selection_rationale": {"type": "string"},
        "recommended_target_duration_seconds": {"type": "number"},
        "timeline": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "source_start_seconds": {"type": "number"},
                    "source_end_seconds": {"type": "number"},
                    "speed_factor": {"type": "number"},
                    "framing": {
                        "type": "string",
                        "enum": ["preserve_original", "crop_vertical_9_16", "contain_vertical_9_16", "blur_background_vertical_9_16"],
                    },
                    "transition_after": {"type": "string", "enum": ["cut", "fade", "none"]},
                    "visual_focus": {"type": "string"},
                    "reason": {"type": "string"},
                    "evidence_times_seconds": {"type": "array", "items": {"type": "number"}},
                },
                "required": [
                    "source_start_seconds", "source_end_seconds", "speed_factor", "framing",
                    "transition_after", "visual_focus", "reason", "evidence_times_seconds",
                ],
            },
        },
        "text_actions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "exact_text": {"type": "string"},
                    "category": {"type": "string"},
                    "action": {"type": "string", "enum": ["keep", "remove", "replace", "review"]},
                    "replacement_text": {"type": "string"},
                    "start_seconds": {"type": "number"},
                    "end_seconds": {"type": "number"},
                    "reason": {"type": "string"},
                },
                "required": ["exact_text", "category", "action", "replacement_text", "start_seconds", "end_seconds", "reason"],
            },
        },
        "overlay_suggestions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "text": {"type": "string"},
                    "start_seconds": {"type": "number"},
                    "end_seconds": {"type": "number"},
                    "placement": {"type": "string", "enum": ["top", "center", "bottom", "none"]},
                    "reason": {"type": "string"},
                },
                "required": ["text", "start_seconds", "end_seconds", "placement", "reason"],
            },
        },
        "audio_action": {"type": "string", "enum": ["keep_original", "mute", "replace_later", "review_manually"]},
        "audio_reason": {"type": "string"},
        "uncertainties": {"type": "array", "items": {"type": "string"}},
        "quality_checks": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "video_assessment", "creative_direction", "selection_rationale", "recommended_target_duration_seconds",
        "timeline", "text_actions", "overlay_suggestions", "audio_action", "audio_reason", "uncertainties", "quality_checks",
    ],
}


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise PlanningError(f"Relatório não encontrado: {path}") from exc
    except json.JSONDecodeError as exc:
        raise PlanningError(f"JSON inválido em {path}: linha {exc.lineno}, coluna {exc.colno}: {exc.msg}") from exc
    except OSError as exc:
        raise PlanningError(f"Não foi possível ler {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise PlanningError("O relatório consolidado precisa conter um objeto JSON na raiz.")
    return value


def as_float(value: Any, default: float | None = None) -> float | None:
    try:
        number = float(value)
        return number if number == number and abs(number) != float("inf") else default
    except (TypeError, ValueError):
        return default


def compact_text_blocks(frame: dict[str, Any]) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for block in frame.get("text_blocks", []) or []:
        if not isinstance(block, dict):
            continue
        text = str(block.get("text") or "").strip()
        if not text:
            continue
        blocks.append({
            "text": text[:500],
            "label": block.get("label"),
            "bbox": block.get("bbox"),
        })
    return blocks[:12]


def compact_detections(detections: Any, limit: int = 8) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for det in detections or []:
        if not isinstance(det, dict):
            continue
        label = str(det.get("label") or det.get("category") or "unknown")
        confidence = as_float(det.get("confidence", det.get("score")))
        item: dict[str, Any] = {"label": label}
        if confidence is not None:
            item["confidence"] = round(confidence, 4)
        bbox = det.get("bbox_xyxy", det.get("bbox", det.get("coordinate")))
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            item["bbox_xyxy"] = [round(float(x), 2) for x in bbox]
        if det.get("track_id") is not None:
            item["track_id"] = det.get("track_id")
        output.append(item)
    output.sort(key=lambda x: x.get("confidence", 0), reverse=True)
    return output[:limit]


def summarize_labels(frames: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    aggregated: dict[str, dict[str, Any]] = {}
    for frame in frames:
        t = as_float(frame.get("time_seconds"), 0.0) or 0.0
        for det in frame.get(key, []) or []:
            if not isinstance(det, dict):
                continue
            label = str(det.get("label") or "unknown")
            entry = aggregated.setdefault(label, {"label": label, "detections": 0, "timestamps": [], "scores": []})
            entry["detections"] += 1
            entry["timestamps"].append(round(t, 3))
            score = as_float(det.get("confidence"))
            if score is not None:
                entry["scores"].append(score)
    result: list[dict[str, Any]] = []
    for entry in aggregated.values():
        scores = entry.pop("scores")
        times = entry["timestamps"]
        entry["frames_present"] = len(set(times))
        entry["first_seen_seconds"] = min(times) if times else None
        entry["last_seen_seconds"] = max(times) if times else None
        entry["mean_confidence"] = round(sum(scores) / len(scores), 4) if scores else None
        result.append(entry)
    result.sort(key=lambda x: (x["frames_present"], x["detections"]), reverse=True)
    return result[:30]


def build_context(report: dict[str, Any], *, max_frames: int = 24) -> dict[str, Any]:
    video = report.get("video") if isinstance(report.get("video"), dict) else {}
    raw_frames = report.get("frames") if isinstance(report.get("frames"), list) else []
    frames = [f for f in raw_frames if isinstance(f, dict)]
    frames.sort(key=lambda f: as_float(f.get("time_seconds"), 0.0) or 0.0)

    # Seleciona quadros distribuídos ao longo do vídeo para limitar o contexto enviado ao Ollama.
    if len(frames) > max_frames:
        indexes = sorted({round(i * (len(frames) - 1) / (max_frames - 1)) for i in range(max_frames)}) if max_frames > 1 else [0]
        sampled = [frames[i] for i in indexes]
    else:
        sampled = frames

    context_frames: list[dict[str, Any]] = []
    for frame in sampled:
        time_value = as_float(frame.get("time_seconds"), 0.0) or 0.0
        context_frames.append({
            "frame": frame.get("frame"),
            "time_seconds": round(time_value, 3),
            "text_blocks": compact_text_blocks(frame),
            "groundingdino": compact_detections(frame.get("detections_groundingdino")),
            "picodet": compact_detections(frame.get("detections_picodet")),
        })

    text_segments: list[dict[str, Any]] = []
    for segment in report.get("text_segments", []) or []:
        if not isinstance(segment, dict):
            continue
        text = str(segment.get("text") or "").strip()
        if not text:
            continue
        text_segments.append({
            "text": text[:700],
            "categories": segment.get("categories", []),
            "first_seen_seconds": as_float(segment.get("first_seen_seconds"), 0.0),
            "last_seen_seconds": as_float(segment.get("last_observed_seconds", segment.get("last_seen_seconds")), 0.0),
            "appearances": segment.get("appearances"),
            "observed_span_seconds": as_float(segment.get("observed_span_seconds"), 0.0),
            "bbox": segment.get("bbox"),
        })
    text_segments = text_segments[:60]

    tracks_out: list[dict[str, Any]] = []
    for track in report.get("groundingdino_tracks", []) or []:
        if not isinstance(track, dict):
            continue
        tracks_out.append({
            "track_id": track.get("track_id"),
            "label": track.get("label"),
            "first_seen_seconds": as_float(track.get("first_seen_seconds")),
            "last_seen_seconds": as_float(track.get("last_seen_seconds")),
            "frames_seen": track.get("frames_seen"),
            "observed_span_seconds": as_float(track.get("observed_span_seconds")),
            "mean_confidence": as_float(track.get("mean_confidence")),
        })
    tracks_out = tracks_out[:60]

    scenes = report.get("scene_analysis")
    scene_context: dict[str, Any] | None = None
    if isinstance(scenes, dict):
        scene_context = {
            "cut_times_seconds": scenes.get("cut_times_seconds", [])[:100],
            "scenes": (scenes.get("scenes", []) or [])[:80],
            "threshold": scenes.get("threshold"),
            "duration_seconds": as_float(scenes.get("duration_seconds")),
        }

    duration = as_float(video.get("duration_seconds", video.get("duration")))
    if duration is None and isinstance(scene_context, dict):
        duration = scene_context.get("duration_seconds")
    if duration is None:
        duration = as_float(report.get("duration_seconds"))

    return {
        "video": {
            "path": video.get("path"),
            "duration_seconds": duration,
            "width": video.get("width"),
            "height": video.get("height"),
            "frame_rate": video.get("frame_rate"),
            "video_codec": video.get("video_codec"),
            "audio_codec": video.get("audio_codec"),
            "audio_sample_rate": video.get("audio_sample_rate"),
            "audio_channels": video.get("audio_channels"),
        },
        "sampling": report.get("sampling", {}),
        "ocr_text_segments": text_segments,
        "groundingdino_summary": report.get("groundingdino_summary"),
        "groundingdino_tracks": tracks_out,
        "detector_label_summary": summarize_labels(frames, "detections_groundingdino"),
        "picodet_summary": report.get("picodet_summary"),
        "sampled_frames": context_frames,
        "scene_analysis": scene_context,
        "known_limitations": report.get("limitations", []),
        "frame_count_in_report": len(frames),
    }


def normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


def parse_model_json(content: str) -> dict[str, Any]:
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        start = text.find("{")
        if start < 0:
            raise PlanningError("A LLM não retornou um objeto JSON.")
        try:
            value, _ = decoder.raw_decode(text[start:])
        except json.JSONDecodeError as exc:
            raise PlanningError(f"A resposta da LLM não contém JSON válido: {exc}") from exc
    if not isinstance(value, dict):
        raise PlanningError("A resposta da LLM precisa ser um objeto JSON.")
    return value


def validate_and_enrich_plan(
    plan: dict[str, Any],
    context: dict[str, Any],
    *,
    target_duration: float,
) -> tuple[dict[str, Any], list[str]]:
    warnings: list[str] = []
    video_duration = as_float(context.get("video", {}).get("duration_seconds"))
    if not isinstance(plan.get("timeline"), list) or not plan["timeline"]:
        raise PlanningError("O plano da LLM não contém segmentos em 'timeline'.")

    timeline: list[dict[str, Any]] = []
    output_cursor = 0.0
    for index, raw in enumerate(plan["timeline"], start=1):
        if not isinstance(raw, dict):
            warnings.append(f"Segmento {index} ignorado: estrutura inválida.")
            continue
        start = as_float(raw.get("source_start_seconds"))
        end = as_float(raw.get("source_end_seconds"))
        speed = as_float(raw.get("speed_factor"), 1.0) or 1.0
        if start is None or end is None or start < 0 or end <= start:
            warnings.append(f"Segmento {index} ignorado: intervalo de origem inválido.")
            continue
        if video_duration is not None and end > video_duration + 0.05:
            warnings.append(f"Segmento {index} ajustado ao final do vídeo ({video_duration:.3f}s).")
            end = min(end, video_duration)
        if end <= start:
            continue
        if not 0.5 <= speed <= 2.0:
            warnings.append(f"Segmento {index}: velocidade {speed} fora do intervalo seguro; ajustada para 1.0.")
            speed = 1.0
        output_duration = (end - start) / speed
        segment = {
            "order": len(timeline) + 1,
            "source_start_seconds": round(start, 3),
            "source_end_seconds": round(end, 3),
            "output_start_seconds": round(output_cursor, 3),
            "output_end_seconds": round(output_cursor + output_duration, 3),
            "output_duration_seconds": round(output_duration, 3),
            "speed_factor": round(speed, 3),
            "framing": raw.get("framing", "preserve_original"),
            "transition_after": raw.get("transition_after", "cut"),
            "visual_focus": str(raw.get("visual_focus", ""))[:300],
            "reason": str(raw.get("reason", ""))[:700],
            "evidence_times_seconds": [
                round(float(t), 3) for t in (raw.get("evidence_times_seconds") or [])
                if as_float(t) is not None and float(t) >= 0 and (video_duration is None or float(t) <= video_duration)
            ][:20],
        }
        if segment["framing"] not in {"preserve_original", "crop_vertical_9_16", "contain_vertical_9_16", "blur_background_vertical_9_16"}:
            segment["framing"] = "preserve_original"
            warnings.append(f"Segmento {index}: enquadramento desconhecido; mantido original.")
        if segment["transition_after"] not in {"cut", "fade", "none"}:
            segment["transition_after"] = "cut"
        timeline.append(segment)
        output_cursor += output_duration

    if not timeline:
        raise PlanningError("Nenhum segmento válido restou após validar os intervalos.")

    difference = target_duration - output_cursor
    if abs(difference) > 0.5:
        warnings.append(
            f"A duração calculada da sequência é {output_cursor:.2f}s, diferente da meta de {target_duration:.2f}s. Ajuste o plano antes de executar a edição."
        )
    elif difference > 0:
        warnings.append(f"A sequência fica {difference:.2f}s abaixo da meta; pode ser necessário estender o último trecho.")
    elif difference < 0:
        warnings.append(f"A sequência excede a meta em {abs(difference):.2f}s; será necessário encurtar um trecho.")

    known_texts = {
        normalize_text(str(item.get("text", "")))
        for item in context.get("ocr_text_segments", []) if item.get("text")
    }
    clean_text_actions: list[dict[str, Any]] = []
    for item in plan.get("text_actions", []) or []:
        if not isinstance(item, dict):
            continue
        exact = str(item.get("exact_text", "")).strip()
        action = str(item.get("action", "review"))
        if normalize_text(exact) not in known_texts:
            warnings.append(f"Ação de texto não corresponde exatamente ao OCR: {exact[:100]!r}; marcada para revisão.")
            action = "review"
        start = max(0.0, as_float(item.get("start_seconds"), 0.0) or 0.0)
        end = max(start, as_float(item.get("end_seconds"), start) or start)
        if video_duration is not None:
            end = min(end, video_duration)
        clean_text_actions.append({
            "exact_text": exact,
            "category": str(item.get("category", "texto_na_tela")),
            "action": action if action in {"keep", "remove", "replace", "review"} else "review",
            "replacement_text": str(item.get("replacement_text", ""))[:200],
            "start_seconds": round(start, 3),
            "end_seconds": round(end, 3),
            "reason": str(item.get("reason", ""))[:700],
        })
    plan["timeline"] = timeline
    plan["text_actions"] = clean_text_actions
    plan["overlay_suggestions"] = [
        item for item in (plan.get("overlay_suggestions") or [])
        if isinstance(item, dict)
        and as_float(item.get("start_seconds")) is not None
        and as_float(item.get("end_seconds")) is not None
        and 0 <= float(item["start_seconds"]) < float(item["end_seconds"]) <= (video_duration or target_duration) + 0.05
    ][:8]
    plan["recommended_target_duration_seconds"] = target_duration
    plan["calculated_output_duration_seconds"] = round(output_cursor, 3)
    return plan, warnings


def check_ollama_model(host: str, model: str, timeout: float) -> None:
    url = host.rstrip("/") + "/api/tags"
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise PlanningError(
            f"Não consegui acessar Ollama em {host}. Verifique se o Ollama está aberto. Detalhe: {exc}"
        ) from exc
    except (json.JSONDecodeError, OSError) as exc:
        raise PlanningError(f"Resposta inválida ao consultar modelos do Ollama: {exc}") from exc
    installed = [str(item.get("name") or item.get("model") or "") for item in payload.get("models", [])]
    if model not in installed:
        base = model.split(":", 1)[0]
        matches = [name for name in installed if name.split(":", 1)[0] == base]
        if not matches:
            listed = ", ".join(installed) if installed else "nenhum modelo listado"
            raise PlanningError(
                f"Modelo '{model}' não encontrado no Ollama. Modelos disponíveis: {listed}. "
                "Consulte 'ollama list' e execute novamente com --model NOME_DO_MODELO."
            )


def call_ollama(
    *, host: str, model: str, context: dict[str, Any], target_duration: float,
    instruction: str, timeout: float, num_ctx: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    system_prompt = (
        "Você é um editor de vídeos curtos para divulgação de produtos. "
        "Sua tarefa é PROPOR um plano de edição a partir de um relatório técnico estruturado. "
        "Você NÃO recebeu os quadros/imagens do vídeo, apenas textos OCR, detecções, horários, caixas e metadados. "
        "Não diga que viu imagens nem invente detalhes visuais. Trate rótulos de detectores e suas confianças como pistas incertas. "
        "Detecções com rótulos parecidos podem ser a mesma coisa; não conte cada prompt como um objeto diferente. "
        "Não invente características, desempenho, preço, desconto, garantia ou benefícios do produto. "
        "Não transforme pessoas detectadas em endossantes nem atribua falas a elas. "
        "Preserve o produto como foco. Recomende manter áudio original por padrão, pois o relatório não contém análise semântica do áudio. "
        "Se um texto promocional parecer sazonal/antigo, recomende revisar ou remover; não invente preço substituto. "
        "Os tempos devem estar dentro da duração do vídeo. Escolha segmentos de origem que componham aproximadamente a duração solicitada. "
        "Para vídeos curtos, não invente vários cortes: uma sequência contínua pode ser a melhor opção. "
        "Responda em português do Brasil, de forma objetiva, e retorne apenas o JSON solicitado."
    )
    user_payload = {
        "tarefa": "Analisar os dados e propor um plano de edição. Não executar a edição.",
        "duracao_alvo_segundos": target_duration,
        "instrucao_adicional": instruction,
        "dados_observados": context,
        "regras": [
            "Cada item da timeline representa um trecho que será mantido no vídeo final.",
            "Os intervalos source_start_seconds e source_end_seconds são tempos do vídeo original.",
            "A soma de (source_end - source_start) / speed_factor deve ficar próxima da duração-alvo.",
            "Use speed_factor=1.0, salvo necessidade real e justificada; não acelere para esconder falta de material.",
            "Inclua somente textos literalmente presentes em ocr_text_segments em text_actions.exact_text.",
            "Não proponha remover ou alterar o produto físico. Esta versão não faz segmentação nem troca de fundo.",
            "Framing deve ser preservação original ou ajuste de enquadramento; não proponha blur_background porque não há módulo de fundo nesta etapa.",
            "Use evidence_times_seconds para citar tempos que realmente aparecem nos dados recebidos.",
            "Se não houver evidência suficiente para escolher um detalhe, registre em uncertainties.",
            "O plano será revisado por uma pessoa antes de qualquer edição automática."
        ],
    }
    request_body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ],
        "stream": False,
        "format": PLAN_SCHEMA,
        "options": {"temperature": 0, "top_p": 0.9, "num_ctx": num_ctx, "num_predict": 3000},
        "keep_alive": "5m",
    }
    request = urllib.request.Request(
        host.rstrip("/") + "/api/chat",
        data=json.dumps(request_body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            api_result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace")[:2000]
        raise PlanningError(f"Ollama retornou HTTP {exc.code}: {details}") from exc
    except urllib.error.URLError as exc:
        raise PlanningError(f"Falha de conexão com Ollama: {exc}") from exc
    except TimeoutError as exc:
        raise PlanningError(f"Ollama excedeu o tempo limite de {timeout:g} segundos.") from exc
    except (json.JSONDecodeError, OSError) as exc:
        raise PlanningError(f"Não foi possível interpretar a resposta de Ollama: {exc}") from exc

    message = api_result.get("message") or {}
    content = str(message.get("content") or "").strip()
    if not content:
        raise PlanningError("Ollama respondeu sem conteúdo em message.content.")
    plan = parse_model_json(content)
    metrics = {
        "model": api_result.get("model", model),
        "total_duration_ns": api_result.get("total_duration"),
        "load_duration_ns": api_result.get("load_duration"),
        "prompt_eval_count": api_result.get("prompt_eval_count"),
        "eval_count": api_result.get("eval_count"),
    }
    return plan, metrics


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Usa uma LLM local via Ollama para propor um plano de edição; não altera o vídeo."
    )
    parser.add_argument("report", help="Caminho de relatorio_analise_completa.json")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Modelo Ollama (padrão: {DEFAULT_MODEL})")
    parser.add_argument("--host", default=DEFAULT_OLLAMA_HOST, help="URL base do Ollama")
    parser.add_argument("--duration", type=float, default=10.0, help="Duração final desejada em segundos")
    parser.add_argument("--instruction", default="Criar um vídeo promocional curto, claro e dinâmico, priorizando a demonstração visual do produto e removendo chamadas antigas que não devam ser reutilizadas.", help="Orientação adicional para a LLM")
    parser.add_argument("--timeout", type=float, default=900.0, help="Tempo máximo de espera pela resposta do Ollama")
    parser.add_argument("--num-ctx", type=int, default=8192, help="Contexto solicitado ao Ollama")
    parser.add_argument("--max-frames-context", type=int, default=24, help="Máximo de quadros amostrados enviados à LLM")
    parser.add_argument("--output", help="Arquivo JSON de saída")
    parser.add_argument("--skip-model-check", action="store_true", help="Não consulta /api/tags antes da geração")
    args = parser.parse_args()

    try:
        if args.duration <= 0:
            raise PlanningError("--duration precisa ser maior que zero.")
        if args.timeout <= 0 or args.num_ctx < 1024 or args.max_frames_context < 1:
            raise PlanningError("Timeout, num_ctx ou limite de quadros inválido.")
        report_path = Path(args.report).expanduser().resolve()
        report = read_json(report_path)
        context = build_context(report, max_frames=args.max_frames_context)
        video_duration = as_float(context.get("video", {}).get("duration_seconds"))
        if video_duration is None:
            raise PlanningError("Não encontrei a duração do vídeo no relatório consolidado.")
        if args.duration > video_duration + 0.05:
            raise PlanningError(
                f"A duração-alvo ({args.duration:.2f}s) é maior que o vídeo de origem ({video_duration:.2f}s). "
                "Reduza --duration ou use outro vídeo."
            )
        if not args.skip_model_check:
            check_ollama_model(args.host, args.model, min(args.timeout, 20.0))

        print("\nPLANEJAMENTO DE EDIÇÃO COM LLM LOCAL")
        print("------------------------------------")
        print(f"Relatório:       {report_path}")
        print(f"Vídeo:           {context['video'].get('path')}")
        print(f"Duração origem:  {video_duration:.3f}s")
        print(f"Duração alvo:    {args.duration:.2f}s")
        print(f"Modelo Ollama:   {args.model}")
        print(f"Quadros contexto:{len(context['sampled_frames']):>4}")
        print("Modo:            somente planejamento (não edita o vídeo)")

        plan, metrics = call_ollama(
            host=args.host,
            model=args.model,
            context=context,
            target_duration=args.duration,
            instruction=args.instruction,
            timeout=args.timeout,
            num_ctx=args.num_ctx,
        )
        plan, validation_warnings = validate_and_enrich_plan(plan, context, target_duration=args.duration)
        output_dir = report_path.parent / "planos_edicao"
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = Path(args.output).expanduser().resolve() if args.output else output_dir / "plano_edicao_ia.json"
        output_path.parent.mkdir(parents=True, exist_ok=True)

        final_report = {
            "plan_version": "0.1.0",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "source_report": str(report_path),
            "source_video": context["video"].get("path"),
            "ollama": {"host": args.host.rstrip("/"), **metrics},
            "target_duration_seconds": args.duration,
            "planning_only": True,
            "human_approval_required": True,
            "context_summary": {
                "frame_count_in_report": context["frame_count_in_report"],
                "frames_sent_to_model": len(context["sampled_frames"]),
                "ocr_segments": len(context["ocr_text_segments"]),
                "grounding_tracks": len(context["groundingdino_tracks"]),
                "scene_count": len((context.get("scene_analysis") or {}).get("scenes", [])),
            },
            "validation_warnings": validation_warnings,
            "context_sent_to_model": context,
            "plan": plan,
        }
        output_path.write_text(json.dumps(final_report, ensure_ascii=False, indent=2), encoding="utf-8")

        print("\nPLANO GERADO")
        print("------------")
        print(f"Avaliação:       {plan.get('video_assessment', '')}")
        print(f"Direção:         {plan.get('creative_direction', '')}")
        print(f"Trechos:         {len(plan.get('timeline', []))}")
        print(f"Ações de texto:  {len(plan.get('text_actions', []))}")
        print(f"Sobreposições:   {len(plan.get('overlay_suggestions', []))}")
        print(f"Áudio:           {plan.get('audio_action')}")
        print(f"Duração planejada: {plan.get('calculated_output_duration_seconds', 0):.2f}s")
        if validation_warnings:
            print("\nAVISOS PARA REVISÃO")
            for warning in validation_warnings:
                print(f"- {warning}")
        print(f"\nArquivo:         {output_path}")
        print("Nenhum vídeo foi alterado. Revise o JSON antes de qualquer execução.")
        return 0
    except (PlanningError, OSError, ValueError, TypeError) as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
