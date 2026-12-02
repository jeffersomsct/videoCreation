from __future__ import annotations

import math
from datetime import datetime
from typing import Any


def _to_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _align_datetimes(first: datetime, second: datetime) -> tuple[datetime, datetime]:
    # Se apenas uma data tiver fuso, assume o mesmo fuso da outra data.
    if first.tzinfo is None and second.tzinfo is not None:
        first = first.replace(tzinfo=second.tzinfo)
    elif first.tzinfo is not None and second.tzinfo is None:
        second = second.replace(tzinfo=first.tzinfo)
    return first, second


def calculate_score(content: dict[str, Any], snapshots: list[dict[str, Any]], saturation_count: int) -> dict[str, Any]:
    snapshots = sorted(snapshots, key=lambda item: item["captured_at"])
    latest = snapshots[-1] if snapshots else None
    previous = snapshots[-2] if len(snapshots) >= 2 else None

    score: dict[str, Any] = {
        "views": latest["views"] if latest else 0,
        "growth_views": None,
        "views_per_hour": None,
        "growth_percent": None,
        "engagement_rate": None,
        "saturation_count": saturation_count,
        "saturation_score": min(100.0, max(0, saturation_count - 1) * 10.0),
        "opportunity_score": None,
        "confidence": "sem histórico",
    }
    if latest is None:
        return score

    total_engagement = latest["likes"] + latest["comments"] + latest["shares"]
    engagement_rate = total_engagement / max(latest["views"], 1)
    score["engagement_rate"] = engagement_rate

    if previous is None:
        score["confidence"] = "aguardando 2ª coleta"
        return score

    current_dt = _to_datetime(latest["captured_at"])
    previous_dt = _to_datetime(previous["captured_at"])
    if current_dt is None or previous_dt is None:
        score["confidence"] = "datas inválidas"
        return score
    current_dt, previous_dt = _align_datetimes(current_dt, previous_dt)
    elapsed_hours = (current_dt - previous_dt).total_seconds() / 3600
    if elapsed_hours <= 0:
        score["confidence"] = "intervalo inválido"
        return score

    growth_views = latest["views"] - previous["views"]
    views_per_hour = max(0.0, growth_views / elapsed_hours)
    growth_percent = (growth_views / max(previous["views"], 1)) * 100.0

    # Escalas iniciais heurísticas. Serão calibradas com dados reais do usuário.
    growth_score = min(100.0, 100.0 * math.log1p(views_per_hour) / math.log1p(5000.0))
    engagement_score = min(100.0, engagement_rate / 0.10 * 100.0)

    published_dt = _to_datetime(content.get("published_at"))
    age_score = 50.0  # neutro quando a data de publicação não estiver disponível
    if published_dt is not None:
        published_dt, current_for_age = _align_datetimes(published_dt, current_dt)
        age_days = max(0.0, (current_for_age - published_dt).total_seconds() / 86400)
        age_score = max(0.0, 100.0 * (1.0 - age_days / 30.0))

    saturation_score = score["saturation_score"]
    opportunity = (
        growth_score * 0.50
        + engagement_score * 0.20
        + age_score * 0.15
        + (100.0 - saturation_score) * 0.15
    )

    score.update({
        "growth_views": growth_views,
        "views_per_hour": views_per_hour,
        "growth_percent": growth_percent,
        "growth_score": growth_score,
        "engagement_score": engagement_score,
        "freshness_score": age_score,
        "opportunity_score": max(0.0, min(100.0, opportunity)),
        "confidence": "alta" if len(snapshots) >= 4 else "média",
    })
    return score
