from __future__ import annotations

from collections import defaultdict
from typing import Any

from radar.db import connect
from radar.normalizer import normalize_key
from radar.scoring import calculate_score


def _load_snapshots(connection, content_id: int) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in connection.execute(
            "SELECT * FROM snapshots WHERE content_id=? ORDER BY captured_at",
            (content_id,),
        ).fetchall()
    ]


def _aggregate_product(
    product_key: str,
    video_rows: list[dict[str, Any]],
    snapshots_by_id: dict[int, list[dict[str, Any]]],
) -> dict[str, Any]:
    """Cria um item de ranking por produto a partir dos vídeos associados.

    As métricas de visualização são somadas usando a última coleta de cada vídeo.
    Crescimento/h é somado por vídeo, desde que cada vídeo tenha pelo menos duas
    coletas válidas. O engajamento é ponderado pelo total de visualizações.
    """
    scored_videos: list[dict[str, Any]] = []
    latest_views = 0
    latest_interactions = 0
    total_growth = 0
    total_views_per_hour = 0.0
    previous_views_for_growth = 0
    videos_with_growth = 0
    total_snapshot_count = 0
    confidence_levels: list[str] = []

    for video in video_rows:
        snapshots = snapshots_by_id.get(video["id"], [])
        total_snapshot_count += len(snapshots)
        metrics = calculate_score(video, snapshots, len(video_rows))
        latest = snapshots[-1] if snapshots else None
        previous = snapshots[-2] if len(snapshots) >= 2 else None

        if latest is not None:
            latest_views += int(latest["views"])
            latest_interactions += (
                int(latest["likes"]) + int(latest["comments"]) + int(latest["shares"])
            )
        if previous is not None and metrics["growth_views"] is not None:
            previous_views_for_growth += int(previous["views"])
            total_growth += int(metrics["growth_views"])
            total_views_per_hour += float(metrics["views_per_hour"] or 0.0)
            videos_with_growth += 1

        if metrics["opportunity_score"] is not None:
            confidence_levels.append(str(metrics["confidence"]))
        scored_videos.append({"content": video, "metrics": metrics, "snapshot_count": len(snapshots)})

    # Uma nota do produto é a média ponderada das notas dos vídeos pelo alcance
    # atual. Assim, um vídeo com poucas visualizações não pesa igual a um grande.
    valid_scores = [item for item in scored_videos if item["metrics"]["opportunity_score"] is not None]
    if valid_scores:
        score_weight = sum(max(1, int(item["metrics"]["views"])) for item in valid_scores)
        opportunity_score = sum(
            float(item["metrics"]["opportunity_score"])
            * max(1, int(item["metrics"]["views"]))
            for item in valid_scores
        ) / score_weight
        confidence = "alta" if all(item["metrics"]["confidence"] == "alta" for item in valid_scores) else "média"
    else:
        opportunity_score = None
        confidence = "aguardando 2ª coleta"

    growth_percent = None
    if videos_with_growth and previous_views_for_growth > 0:
        growth_percent = total_growth / previous_views_for_growth * 100.0

    first_video = video_rows[0]
    product_name = next((v["product_name"] for v in video_rows if v["product_name"]), "")
    category = next((v["category"] for v in video_rows if v["category"]), "")
    region_values = sorted({v["region"] for v in video_rows if v.get("region")})
    sources = sorted({v["source"] for v in video_rows if v.get("source")})

    content = {
        "id": None,
        "source": ", ".join(sources),
        "external_id": product_key,
        "kind": "product",
        "title": product_name or first_video["title"] or product_key,
        "product_name": product_name,
        "product_key": product_key,
        "category": category,
        "url": "",
        "published_at": min(
            (v["published_at"] for v in video_rows if v.get("published_at")),
            default=None,
        ),
        "region": ", ".join(region_values),
        "price": next((v["price"] for v in video_rows if v.get("price") is not None), None),
        "commission": next((v["commission"] for v in video_rows if v.get("commission") is not None), None),
    }
    metrics = {
        "views": latest_views,
        "growth_views": total_growth if videos_with_growth else None,
        "views_per_hour": total_views_per_hour if videos_with_growth else None,
        "growth_percent": growth_percent,
        "engagement_rate": latest_interactions / latest_views if latest_views > 0 else None,
        "saturation_count": len(video_rows),
        "saturation_score": min(100.0, max(0, len(video_rows) - 1) * 10.0),
        "opportunity_score": opportunity_score,
        "confidence": confidence,
    }
    return {
        "content": content,
        "metrics": metrics,
        "snapshot_count": total_snapshot_count,
        "video_count": len(video_rows),
        "videos": scored_videos,
    }


def get_ranked_items(db_path: str, kind: str = "all") -> list[dict[str, Any]]:
    with connect(db_path) as connection:
        if kind == "product":
            # O ranking por produto é derivado dos vídeos associados, não exige
            # registros artificiais com kind='product' no CSV.
            video_rows = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM contents WHERE kind='video' ORDER BY product_key, id"
                ).fetchall()
            ]
            groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for video in video_rows:
                key = video["product_key"] or normalize_key(video["product_name"] or video["title"])
                if key:
                    groups[key].append(video)

            ranked = []
            for key, group in groups.items():
                snapshots_by_id = {video["id"]: _load_snapshots(connection, video["id"]) for video in group}
                ranked.append(_aggregate_product(key, group, snapshots_by_id))
        else:
            if kind == "all":
                contents = connection.execute("SELECT * FROM contents").fetchall()
            else:
                contents = connection.execute("SELECT * FROM contents WHERE kind=?", (kind,)).fetchall()

            all_content_rows = connection.execute(
                "SELECT id, kind, product_key FROM contents WHERE product_key <> ''"
            ).fetchall()
            saturation_by_key: dict[str, int] = {}
            for row in all_content_rows:
                if row["kind"] == "video":
                    saturation_by_key[row["product_key"]] = saturation_by_key.get(row["product_key"], 0) + 1

            ranked = []
            for content_row in contents:
                content = dict(content_row)
                snapshots = _load_snapshots(connection, content["id"])
                saturation = saturation_by_key.get(content["product_key"], 1) if content["kind"] == "video" else 1
                metrics = calculate_score(content, snapshots, saturation)
                ranked.append({"content": content, "metrics": metrics, "snapshot_count": len(snapshots)})

    ranked.sort(
        key=lambda item: (
            item["metrics"]["opportunity_score"] is not None,
            item["metrics"]["opportunity_score"] or -1,
            item["metrics"]["views"],
        ),
        reverse=True,
    )
    return ranked


def get_history(db_path: str, source: str, external_id: str, kind: str = "video") -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    with connect(db_path) as connection:
        content_row = connection.execute(
            "SELECT * FROM contents WHERE source=? AND external_id=? AND kind=?",
            (source, external_id, kind),
        ).fetchone()
        if content_row is None:
            return None, []
        content = dict(content_row)
        snapshots = _load_snapshots(connection, content["id"])
        return content, snapshots
