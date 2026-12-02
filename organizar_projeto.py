#!/usr/bin/env python3
"""Cria a estrutura de pastas e migra saídas antigas do Downloads para o projeto.

Modos:
  python organizar_projeto.py init
  python organizar_projeto.py migrar "videos\\bruto\\luzes natal.mp4" --dry-run
  python organizar_projeto.py migrar "videos\\bruto\\luzes natal.mp4" --move

Por segurança, o modo de migração só move arquivos quando --move é informado.
Sem --move, copia os arquivos.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from project_paths import (
    ANALISES_ROOT,
    CONFIG_ROOT,
    LOGS_ROOT,
    PROJECT_ROOT,
    VIDEOS_BRUTO,
    VIDEOS_PROCESSADOS,
    analysis_dir_for,
    editions_dir_for,
    ensure_project_dirs,
    resolve_video_input,
)


class OrganizeError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def unique_destination(destination: Path) -> Path:
    if not destination.exists():
        return destination
    stem, suffix = destination.stem, destination.suffix
    counter = 1
    while True:
        candidate = destination.with_name(f"{stem}_migrado_{counter}{suffix}")
        if not candidate.exists():
            return candidate
        counter += 1


def transfer_file(source: Path, destination: Path, *, move: bool, dry_run: bool) -> dict[str, Any]:
    if not dry_run:
        destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        try:
            same = source.is_file() and destination.is_file() and source.stat().st_size == destination.stat().st_size and sha256(source) == sha256(destination)
        except OSError:
            same = False
        if same:
            action = "duplicado_igual"
            if move and not dry_run:
                source.unlink()
            return {"source": str(source), "destination": str(destination), "action": action}
        destination = unique_destination(destination)

    action = "mover" if move else "copiar"
    if not dry_run:
        if move:
            try:
                shutil.move(str(source), str(destination))
            except OSError:
                shutil.copy2(source, destination)
                source.unlink()
        else:
            shutil.copy2(source, destination)
    return {"source": str(source), "destination": str(destination), "action": action}


def transfer_tree(source_dir: Path, destination_dir: Path, *, move: bool, dry_run: bool) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for source in sorted(source_dir.rglob("*")):
        if not source.is_file():
            continue
        relative = source.relative_to(source_dir)
        records.append(transfer_file(source, destination_dir / relative, move=move, dry_run=dry_run))
    if move and not dry_run:
        # Remove somente diretórios que ficaram vazios; não apaga diretórios com arquivos não movidos.
        for directory in sorted((p for p in source_dir.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
            try:
                directory.rmdir()
            except OSError:
                pass
        try:
            source_dir.rmdir()
        except OSError:
            pass
    return records



def rewrite_json_references(analysis_dir: Path, replacements: dict[str, str], *, dry_run: bool) -> list[str]:
    """Atualiza caminhos absolutos antigos dentro dos relatórios JSON migrados."""
    changed: list[str] = []
    if not analysis_dir.is_dir():
        return changed
    for json_path in analysis_dir.rglob("*.json"):
        try:
            original = json_path.read_text(encoding="utf-8-sig")
            updated = original
            for old, new in replacements.items():
                if old:
                    updated = updated.replace(old, new)
            if updated != original:
                changed.append(str(json_path))
                if not dry_run:
                    json_path.write_text(updated, encoding="utf-8")
        except (OSError, UnicodeError):
            continue
    return changed

def command_init(_: argparse.Namespace) -> int:
    paths = ensure_project_dirs()
    # Deixa a configuração atual no lugar, mas padroniza uma cópia em config/.
    root_config = PROJECT_ROOT / "paddleocr_video.json"
    target_config = CONFIG_ROOT / "paddleocr_video.json"
    if root_config.is_file() and not target_config.is_file():
        shutil.copy2(root_config, target_config)
        print(f"Configuração copiada para: {target_config}")

    print("\nESTRUTURA DO PROJETO")
    print("--------------------")
    for label in ("root", "bruto", "processados", "analises", "config", "logs"):
        print(f"{label:12}: {paths[label]}")
    print("\nPastas prontas. Nenhum vídeo ou relatório foi movido pelo comando init.")
    return 0


def command_migrate(args: argparse.Namespace) -> int:
    ensure_project_dirs()
    video_path = resolve_video_input(args.video)
    if not video_path.is_file():
        raise OrganizeError(
            f"Vídeo de referência não encontrado: {video_path}. "
            "Coloque o vídeo em videos/bruto ou informe o caminho completo."
        )

    stem = video_path.stem
    downloads = Path(args.downloads).expanduser().resolve() if args.downloads else Path.home() / "Downloads"
    if not downloads.is_dir():
        raise OrganizeError(f"Pasta Downloads não encontrada: {downloads}")

    analysis_target = analysis_dir_for(video_path)
    old_video_path = downloads / video_path.name
    old_analysis_path = downloads / f"{stem}_analise_visual"
    records: list[dict[str, Any]] = []
    move = bool(args.move)
    dry_run = bool(args.dry_run)

    # Diretório principal do OCR: mantém quadros, JSONs e visualizações com seus caminhos relativos.
    old_analysis = old_analysis_path
    if old_analysis.is_dir():
        records.extend(transfer_tree(old_analysis, analysis_target, move=move, dry_run=dry_run))

    # Relatórios auxiliares que eram gravados ao lado do vídeo em Downloads.
    scene_candidates = sorted(downloads.glob(f"{stem}_cenas*.json"))
    for source in scene_candidates:
        records.append(transfer_file(source, analysis_target / "relatorio_cenas.json", move=move, dry_run=dry_run))

    metadata_candidates = sorted(downloads.glob(f"{stem}_analise*.json"))
    metadata_dir = analysis_target / "metadata"
    for source in metadata_candidates:
        records.append(transfer_file(source, metadata_dir / source.name, move=move, dry_run=dry_run))

    # Vídeos exportados vão para videos/processados; relatórios correspondentes vão para analises/<vídeo>/edicoes.
    for source in sorted(downloads.glob(f"{stem}_vertical_*.mp4")):
        records.append(transfer_file(source, VIDEOS_PROCESSADOS / source.name, move=move, dry_run=dry_run))

    for source in sorted(downloads.glob(f"{stem}_vertical_*_relatorio.json")):
        records.append(transfer_file(source, editions_dir_for(video_path) / source.name, move=move, dry_run=dry_run))

    # Também migra relatórios avulsos claramente associados ao vídeo.
    known_suffixes = ("_relatorio_ocr_video.json", "_relatorio_analise_completa.json")
    for suffix in known_suffixes:
        source = downloads / f"{stem}{suffix}"
        if source.is_file():
            records.append(transfer_file(source, analysis_target / source.name, move=move, dry_run=dry_run))

    if not records:
        print(f"Nenhum relatório correspondente a '{stem}' foi encontrado em {downloads}.")
        print(f"A estrutura do projeto já está pronta em {PROJECT_ROOT}.")
        return 0

    action_label = "MOVER" if move else "COPIAR"
    print(f"\nMIGRAÇÃO DE ARQUIVOS — {action_label}{' (SIMULAÇÃO)' if dry_run else ''}")
    print("-" * 56)
    for item in records:
        print(f"{item['action']:18} {item['source']}\n{'':18} -> {item['destination']}")

    replacements = {
        str(old_video_path): str(video_path),
        old_video_path.as_posix(): video_path.as_posix(),
        str(old_analysis_path): str(analysis_target),
        old_analysis_path.as_posix(): analysis_target.as_posix(),
    }
    updated_json = rewrite_json_references(analysis_target, replacements, dry_run=dry_run)
    if updated_json:
        print(f"\nRelatórios JSON com caminhos atualizados: {len(updated_json)}")
        for item in updated_json:
            print(f"  {item}")

    if not dry_run:
        log_path = LOGS_ROOT / f"migracao_{stem.replace(' ', '_')}.json"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(json.dumps({
            "video": str(video_path),
            "downloads": str(downloads),
            "mode": action_label.lower(),
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "items": records,
            "json_references_updated": updated_json,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nRegistro da migração: {log_path}")

    if dry_run:
        print("\nSimulação concluída. Para executar a transferência, repita sem --dry-run e acrescente --move.")
    else:
        print("\nMigração concluída. Confira os destinos antes de apagar qualquer cópia manualmente.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Organiza os vídeos e relatórios dentro do projeto.")
    sub = parser.add_subparsers(dest="command", required=True)

    init_parser = sub.add_parser("init", help="Cria as pastas padrão do projeto.")
    init_parser.set_defaults(func=command_init)

    migrate_parser = sub.add_parser("migrar", help="Migra relatórios e exportações antigos de Downloads.")
    migrate_parser.add_argument("video", help="Vídeo correspondente, preferencialmente em videos/bruto")
    migrate_parser.add_argument("--downloads", help="Pasta Downloads (padrão: Downloads do usuário atual)")
    mode = migrate_parser.add_mutually_exclusive_group()
    mode.add_argument("--move", action="store_true", help="Move os arquivos e remove a origem após transferência bem-sucedida")
    mode.add_argument("--copy", action="store_true", help="Copia os arquivos e mantém a origem (padrão)")
    migrate_parser.add_argument("--dry-run", action="store_true", help="Mostra o que seria transferido sem copiar ou mover")
    migrate_parser.set_defaults(func=command_migrate)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        return args.func(args)
    except (OrganizeError, OSError, ValueError) as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
