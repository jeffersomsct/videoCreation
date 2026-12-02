from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any

from radar.db import connect

BASE_URL = "https://business-api.tiktok.com/open_api/v1.3"
SOURCE_NAME = "tiktok_business_api"


class TikTokAPIError(RuntimeError):
    pass


def _get_json(endpoint: str, params: dict[str, str], access_token: str) -> dict[str, Any]:
    query = urllib.parse.urlencode(params)
    url = f"{BASE_URL}/{endpoint}/?{query}"
    request = urllib.request.Request(
        url,
        headers={
            "Access-Token": access_token,
            "Accept": "application/json",
            "User-Agent": "RadarAfiliadosAI/0.1",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace")[:1000]
        raise TikTokAPIError(f"TikTok respondeu HTTP {exc.code}: {details}") from exc
    except urllib.error.URLError as exc:
        raise TikTokAPIError(f"Falha de conexão com TikTok: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise TikTokAPIError("TikTok retornou uma resposta que não é JSON válido") from exc

    code = payload.get("code")
    if code not in (0, "0", None):
        raise TikTokAPIError(
            f"Erro da API TikTok (código {code}): {payload.get('message', 'sem descrição')}"
        )
    if payload.get("message") not in (None, "", "OK") and code is not None:
        raise TikTokAPIError(f"TikTok: {payload.get('message')}")
    return payload


def _upsert_content(connection, *, external_id: str, kind: str, title: str,
                    category: str, url: str, region: str, product_name: str = "") -> int:
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    # Neste conector, external_id é o ID estável do TikTok.
    connection.execute(
        """INSERT INTO contents
           (source, external_id, kind, title, product_name, product_key, category,
            url, published_at, region, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)
           ON CONFLICT(source, kind, external_id) DO UPDATE SET
             title=excluded.title,
             category=excluded.category,
             url=CASE WHEN excluded.url <> '' THEN excluded.url ELSE contents.url END,
             region=excluded.region,
             updated_at=excluded.updated_at""",
        (SOURCE_NAME, external_id, kind, title, product_name, "", category,
         url, region, now, now),
    )
    row = connection.execute(
        "SELECT id FROM contents WHERE source=? AND kind=? AND external_id=?",
        (SOURCE_NAME, kind, external_id),
    ).fetchone()
    return int(row["id"])


def collect_tiktok_discovery(
    db_path: str,
    *,
    region: str = "BR",
    period: str = "7DAY",
    category: str = "ALL",
    max_hashtags: int = 20,
    include_videos: bool = True,
) -> dict[str, int]:
    """Coleta hashtags em tendência e links dos vídeos relacionados.

    Requer TIKTOK_ACCESS_TOKEN e TIKTOK_ADVERTISER_ID no ambiente.
    A Discovery API é disponibilizada pelo TikTok for Business e o acesso
    depende das permissões da conta/aplicativo.
    """
    access_token = os.environ.get("TIKTOK_ACCESS_TOKEN", "").strip()
    advertiser_id = os.environ.get("TIKTOK_ADVERTISER_ID", "").strip()
    if not access_token or not advertiser_id:
        raise TikTokAPIError(
            "Configure TIKTOK_ACCESS_TOKEN e TIKTOK_ADVERTISER_ID nas variáveis de ambiente."
        )
    if period not in {"1DAY", "7DAY", "30DAY", "120DAY"}:
        raise ValueError("period deve ser 1DAY, 7DAY, 30DAY ou 120DAY")
    if max_hashtags < 1:
        raise ValueError("max_hashtags precisa ser maior que zero")

    trend_payload = _get_json(
        "discovery/trending_list",
        {
            "discovery_type": "HASHTAG",
            "advertiser_id": advertiser_id,
            "country_code": region.upper(),
            "category_name": category.upper(),
            "date_range": period,
        },
        access_token,
    )
    trend_data = trend_payload.get("data") or {}
    hashtag_rows = trend_data.get("list") or trend_data.get("hashtag_list") or []
    if not isinstance(hashtag_rows, list):
        raise TikTokAPIError("Formato inesperado em data.list na resposta de trending_list")
    hashtag_rows = hashtag_rows[:max_hashtags]

    counts = {"hashtags": 0, "historical_snapshots": 0, "videos": 0}
    hashtag_ids: list[str] = []

    with connect(db_path) as connection:
        for item in hashtag_rows:
            hashtag_id = str(item.get("hashtag_id") or "").strip()
            hashtag_name = str(item.get("hashtag_name") or "").strip()
            if not hashtag_id or not hashtag_name:
                continue
            hashtag_ids.append(hashtag_id)
            content_id = _upsert_content(
                connection,
                external_id=hashtag_id,
                kind="hashtag",
                title=f"#{hashtag_name.lstrip('#')}",
                category=str(item.get("category_name") or category.upper()),
                url=f"https://www.tiktok.com/tag/{urllib.parse.quote(hashtag_name.lstrip('#'))}",
                region=region,
            )
            counts["hashtags"] += 1

            # A API fornece até 30 dias de histórico diário de visualizações por hashtag.
            for history in item.get("trending_history") or []:
                date_value = str(history.get("date") or "").strip()
                if not date_value:
                    continue
                try:
                    parsed_date = datetime.strptime(date_value, "%Y-%m-%d")
                except ValueError:
                    continue
                views_daily = history.get("views_daily")
                if views_daily is None:
                    continue
                try:
                    views_daily = max(0, int(views_daily))
                except (TypeError, ValueError):
                    continue
                captured_at = parsed_date.strftime("%Y-%m-%dT12:00:00")
                connection.execute(
                    """INSERT INTO snapshots
                       (content_id, captured_at, views, likes, comments, shares, posts_count)
                       VALUES (?, ?, ?, 0, 0, 0, 0)
                       ON CONFLICT(content_id, captured_at) DO UPDATE SET
                         views=excluded.views""",
                    (content_id, captured_at, views_daily),
                )
                counts["historical_snapshots"] += 1

        connection.commit()

    if include_videos and hashtag_ids:
        # A API aceita no máximo 10 hashtag_ids por chamada.
        for start in range(0, len(hashtag_ids), 10):
            batch = hashtag_ids[start:start + 10]
            video_payload = _get_json(
                "discovery/video_list",
                {
                    "advertiser_id": advertiser_id,
                    "discovery_type": "HASHTAG",
                    "hashtag_ids": json.dumps(batch, separators=(",", ":")),
                    "country_code": region.upper(),
                    "date_range": period,
                },
                access_token,
            )
            video_groups = ((video_payload.get("data") or {}).get("list") or [])
            with connect(db_path) as connection:
                for group in video_groups:
                    hashtag_name = str(group.get("hashtag_name") or "").strip()
                    for video in group.get("top_video_list") or []:
                        video_id = str(video.get("video_id") or "").strip()
                        if not video_id:
                            continue
                        share_url = str(video.get("share_url") or video.get("embed_url") or "").strip()
                        _upsert_content(
                            connection,
                            external_id=video_id,
                            kind="video",
                            title=f"Vídeo em alta — #{hashtag_name.lstrip('#')}",
                            category=f"TikTok / #{hashtag_name.lstrip('#')}",
                            url=share_url,
                            region=region,
                        )
                        counts["videos"] += 1
                connection.commit()

    return counts
