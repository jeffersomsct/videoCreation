from __future__ import annotations

import argparse
import sys
from pathlib import Path

from radar.creative_center import creative_center_links
from radar.db import initialize
from radar.importer import import_csv
from radar.report import get_history, get_ranked_items
from radar.tiktok_api import TikTokAPIError, collect_tiktok_discovery

DEFAULT_DB = "database/radar.db"


def _fmt_number(value: float | int | None, digits: int = 1) -> str:
    if value is None:
        return "—"
    if isinstance(value, int):
        return f"{value:,}".replace(",", ".")
    return f"{value:,.{digits}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def cmd_init(args: argparse.Namespace) -> int:
    initialize(args.db)
    print(f"Banco inicializado: {Path(args.db).resolve()}")
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    initialize(args.db)
    result = import_csv(args.file, args.db)
    print("\nImportação concluída")
    print(f"Linhas lidas:                 {result.rows_read}")
    print(f"Conteúdos criados/atualizados: {result.contents_created_or_updated}")
    print(f"Coletas criadas/atualizadas:   {result.snapshots_created_or_updated}")
    print(f"Linhas com erro:               {result.errors}")
    return 1 if result.errors else 0


def cmd_rank(args: argparse.Namespace) -> int:
    initialize(args.db)
    rows = get_ranked_items(args.db, args.kind)
    if not rows:
        print("Nenhum registro encontrado. Importe um CSV primeiro.")
        return 0

    print(f"\nRADAR DE OPORTUNIDADES — tipo: {args.kind}\n")
    if args.kind == "product":
        header = f"{'OPORT.':>7}  {'VIEWS':>10}  {'CRESC./H':>10}  {'ENG.':>7}  {'VÍDEOS':>7}  {'COLETAS':>7}  PRODUTO"
    else:
        header = f"{'OPORT.':>7}  {'VIEWS':>10}  {'CRESC./H':>10}  {'ENG.':>7}  {'SAT.':>5}  {'COLETAS':>7}  ITEM"
    print(header)
    print("-" * len(header))
    for item in rows[:args.limit]:
        content = item["content"]
        metrics = item["metrics"]
        opportunity = metrics["opportunity_score"]
        opportunity_text = _fmt_number(opportunity, 1) if opportunity is not None else "aguarda"
        growth_text = _fmt_number(metrics["views_per_hour"], 1)
        engagement = metrics["engagement_rate"]
        engagement_text = f"{engagement * 100:.1f}%" if engagement is not None else "—"
        sat_text = str(metrics["saturation_count"]) if content["kind"] == "video" else "—"
        label = content["product_name"] or content["title"] or content["external_id"]
        label = label[:58]
        if args.kind == "product":
            print(
                f"{opportunity_text:>7}  {_fmt_number(metrics['views']):>10}  {growth_text:>10}  "
                f"{engagement_text:>7}  {item['video_count']:>7}  {item['snapshot_count']:>7}  {label}"
            )
        else:
            print(
                f"{opportunity_text:>7}  {_fmt_number(metrics['views']):>10}  {growth_text:>10}  "
                f"{engagement_text:>7}  {sat_text:>5}  {item['snapshot_count']:>7}  {label}"
            )
        if args.details:
            if args.kind == "product":
                print(f"         Fontes: {content['source']} | Região: {content['region']}")
                print(f"         Confiança: {metrics['confidence']} | Crescimento agregado: {_fmt_number(metrics['growth_views'])} views")
                for video in item["videos"]:
                    video_content = video["content"]
                    print(f"         Vídeo: {video_content['source']} | ID: {video_content['external_id']} | Views: {_fmt_number(video['metrics']['views'])}")
                    if video_content["url"]:
                        print(f"         URL: {video_content['url']}")
            else:
                print(f"         Fonte: {content['source']} | ID: {content['external_id']} | Região: {content['region']}")
                if content["url"]:
                    print(f"         URL: {content['url']}")
                print(f"         Confiança: {metrics['confidence']} | Crescimento acumulado: {_fmt_number(metrics['growth_views'])} views")
    if args.kind == "product":
        print("\nObservação: produto = consolidação dos vídeos com o mesmo nome normalizado; crescimento soma os vídeos com pelo menos duas coletas.")
    else:
        print("\nObservação: pontuação heurística inicial; exige pelo menos duas coletas para calcular crescimento.")
    return 0


def cmd_history(args: argparse.Namespace) -> int:
    initialize(args.db)
    content, snapshots = get_history(args.db, args.source, args.external_id, args.kind)
    if content is None:
        print("Registro não encontrado.")
        return 1
    print(f"\n{content['title'] or content['product_name'] or content['external_id']}")
    print(f"Fonte: {content['source']} | Tipo: {content['kind']} | URL: {content['url']}")
    print("\nData da coleta                 Views       Curtidas   Comentários  Compartilhamentos")
    print("-" * 88)
    for row in snapshots:
        print(
            f"{row['captured_at']:<30} {_fmt_number(row['views']):>10}  "
            f"{_fmt_number(row['likes']):>10}  {_fmt_number(row['comments']):>11}  "
            f"{_fmt_number(row['shares']):>17}"
        )
    return 0


def cmd_collect_tiktok(args: argparse.Namespace) -> int:
    initialize(args.db)
    result = collect_tiktok_discovery(
        args.db,
        region=args.region,
        period=args.period,
        category=args.category,
        max_hashtags=args.max_hashtags,
        include_videos=not args.no_videos,
    )
    print("\nColeta TikTok concluída")
    print(f"Hashtags atualizadas:             {result['hashtags']}")
    print(f"Pontos históricos de visualização: {result['historical_snapshots']}")
    print(f"Vídeos relacionados registrados:  {result['videos']}")
    print("\nObservação: a API lista vídeos em alta, mas não entrega as métricas individuais de visualização nesta resposta.")
    return 0


def cmd_sources(args: argparse.Namespace) -> int:
    for title, url in creative_center_links(args.region):
        print(f"{title}\n  {url}\n")
    print("A coleta automática via Discovery API depende de credenciais e aprovação de acesso do TikTok for Business.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="radar-afiliados",
        description="Radar local de tendências e oportunidades para afiliados.",
    )
    parser.add_argument("--db", default=DEFAULT_DB, help=f"Caminho do banco SQLite (padrão: {DEFAULT_DB})")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="Criar/inicializar o banco de dados")
    init_parser.set_defaults(func=cmd_init)

    import_parser = subparsers.add_parser("import-csv", help="Importar vídeos, hashtags, produtos e snapshots de um CSV")
    import_parser.add_argument("file", help="Caminho do CSV")
    import_parser.set_defaults(func=cmd_import)

    rank_parser = subparsers.add_parser("rank", help="Exibir ranking de oportunidades")
    rank_parser.add_argument("--kind", choices=("all", "video", "hashtag", "product"), default="all")
    rank_parser.add_argument("--limit", type=int, default=20)
    rank_parser.add_argument("--details", action="store_true")
    rank_parser.set_defaults(func=cmd_rank)

    history_parser = subparsers.add_parser("history", help="Mostrar histórico de métricas de um conteúdo")
    history_parser.add_argument("source")
    history_parser.add_argument("external_id")
    history_parser.add_argument("--kind", choices=tuple(("video", "hashtag", "product")), default="video")
    history_parser.set_defaults(func=cmd_history)

    tiktok_parser = subparsers.add_parser("collect-tiktok", help="Coletar tendências com a Discovery API oficial do TikTok for Business")
    tiktok_parser.add_argument("--region", default="BR")
    tiktok_parser.add_argument("--period", choices=("1DAY", "7DAY", "30DAY", "120DAY"), default="7DAY")
    tiktok_parser.add_argument("--category", default="ALL")
    tiktok_parser.add_argument("--max-hashtags", type=int, default=20)
    tiktok_parser.add_argument("--no-videos", action="store_true", help="Coletar somente hashtags e histórico")
    tiktok_parser.set_defaults(func=cmd_collect_tiktok)

    sources_parser = subparsers.add_parser("sources", help="Mostrar fontes oficiais para consulta de tendências")
    sources_parser.add_argument("--region", default="BR")
    sources_parser.set_defaults(func=cmd_sources)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (FileNotFoundError, ValueError, OSError, TikTokAPIError) as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # última barreira para mostrar erro útil no CMD
        print(f"Erro inesperado: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3
