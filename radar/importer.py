from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from radar.db import connect
from radar.normalizer import normalize_key

ALLOWED_KINDS = {"video", "hashtag", "product"}
REQUIRED_COLUMNS = {"source", "external_id", "kind"}
NUMERIC_INT_FIELDS = ("views", "likes", "comments", "shares", "posts_count")


@dataclass
class ImportResult:
    rows_read: int = 0
    contents_created_or_updated: int = 0
    snapshots_created_or_updated: int = 0
    errors: int = 0


def _parse_datetime(value: str | None, field_name: str, *, required: bool = False) -> str | None:
    value = (value or "").strip()
    if not value:
        if required:
            raise ValueError(f"campo '{field_name}' é obrigatório")
        return None
    candidate = value.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise ValueError(
            f"'{field_name}' deve estar em ISO 8601, por exemplo 2026-12-01T14:30:00-04:00"
        ) from exc
    return parsed.isoformat(timespec="seconds")


def _parse_int(row: dict[str, Any], field_name: str) -> int:
    raw = (row.get(field_name) or "").strip()
    if not raw:
        return 0
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"'{field_name}' precisa ser um número inteiro") from exc
    if value < 0:
        raise ValueError(f"'{field_name}' não pode ser negativo")
    return value


def _parse_float(row: dict[str, Any], field_name: str) -> float | None:
    raw = (row.get(field_name) or "").strip()
    if not raw:
        return None
    try:
        value = float(raw.replace(",", "."))
    except ValueError as exc:
        raise ValueError(f"'{field_name}' precisa ser numérico") from exc
    if value < 0:
        raise ValueError(f"'{field_name}' não pode ser negativo")
    return value


def import_csv(csv_path: str | Path, db_path: str | Path) -> ImportResult:
    path = Path(csv_path)
    if not path.is_file():
        raise FileNotFoundError(f"CSV não encontrado: {path}")

    result = ImportResult()
    now = datetime.now().astimezone().isoformat(timespec="seconds")

    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        headers = set(reader.fieldnames or [])
        missing = REQUIRED_COLUMNS - headers
        if missing:
            raise ValueError("CSV sem as colunas obrigatórias: " + ", ".join(sorted(missing)))

        with connect(db_path) as connection:
            for line_number, row in enumerate(reader, start=2):
                result.rows_read += 1
                try:
                    source = (row.get("source") or "").strip().lower()
                    external_id = (row.get("external_id") or "").strip()
                    kind = (row.get("kind") or "").strip().lower()
                    if not source:
                        raise ValueError("'source' não pode ficar vazio")
                    if not external_id:
                        raise ValueError("'external_id' não pode ficar vazio")
                    if kind not in ALLOWED_KINDS:
                        raise ValueError("'kind' deve ser video, hashtag ou product")

                    title = (row.get("title") or "").strip()
                    product_name = (row.get("product_name") or "").strip()
                    category = (row.get("category") or "").strip()
                    product_key = normalize_key(product_name or title)
                    url = (row.get("url") or "").strip()
                    region = (row.get("region") or "BR").strip().upper()
                    published_at = _parse_datetime(row.get("published_at"), "published_at")
                    captured_at = _parse_datetime(row.get("captured_at"), "captured_at") or now
                    price = _parse_float(row, "price")
                    commission = _parse_float(row, "commission")
                    metrics = {field: _parse_int(row, field) for field in NUMERIC_INT_FIELDS}

                    connection.execute(
                        """INSERT INTO contents
                           (source, external_id, kind, title, product_name, product_key,
                            category, url, published_at, region, price, commission,
                            created_at, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                           ON CONFLICT(source, kind, external_id) DO UPDATE SET
                             title=CASE WHEN excluded.title <> '' THEN excluded.title ELSE contents.title END,
                             product_name=CASE WHEN excluded.product_name <> '' THEN excluded.product_name ELSE contents.product_name END,
                             product_key=CASE WHEN excluded.product_key <> '' THEN excluded.product_key ELSE contents.product_key END,
                             category=CASE WHEN excluded.category <> '' THEN excluded.category ELSE contents.category END,
                             url=CASE WHEN excluded.url <> '' THEN excluded.url ELSE contents.url END,
                             published_at=COALESCE(excluded.published_at, contents.published_at),
                             region=CASE WHEN excluded.region <> '' THEN excluded.region ELSE contents.region END,
                             price=COALESCE(excluded.price, contents.price),
                             commission=COALESCE(excluded.commission, contents.commission),
                             updated_at=excluded.updated_at""",
                        (source, external_id, kind, title, product_name, product_key,
                         category, url, published_at, region, price, commission, now, now),
                    )
                    result.contents_created_or_updated += 1

                    content_row = connection.execute(
                        "SELECT id FROM contents WHERE source=? AND kind=? AND external_id=?",
                        (source, kind, external_id),
                    ).fetchone()
                    if content_row is None:
                        raise RuntimeError("não foi possível recuperar o registro importado")

                    connection.execute(
                        """INSERT INTO snapshots
                           (content_id, captured_at, views, likes, comments, shares, posts_count)
                           VALUES (?, ?, ?, ?, ?, ?, ?)
                           ON CONFLICT(content_id, captured_at) DO UPDATE SET
                             views=excluded.views, likes=excluded.likes,
                             comments=excluded.comments, shares=excluded.shares,
                             posts_count=excluded.posts_count""",
                        (content_row["id"], captured_at, metrics["views"], metrics["likes"],
                         metrics["comments"], metrics["shares"], metrics["posts_count"]),
                    )
                    result.snapshots_created_or_updated += 1
                except (ValueError, TypeError) as exc:
                    result.errors += 1
                    print(f"Linha {line_number}: {exc}")
            connection.commit()

    return result
