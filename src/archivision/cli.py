from __future__ import annotations

import argparse
import concurrent.futures
import json
import platform
import shlex
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from rich.console import Console
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)
from rich.table import Table
from rich import box

from . import __version__
from .analyzer import create_analyzer
from .config import (
    AppConfig,
    PROVIDER_DEFAULTS,
    SUPPORTED_MODELS,
    resolve_model_name,
    resolve_provider_name,
)
from .db import ArchiveDB
from .exporter import export_csv, export_html, export_json
from .pdf_renderer import (
    RenderedBatch,
    discover_inputs,
    ensure_swift_renderer,
    get_pdf_info,
    render_pdf_batches,
    stitch_images_to_batches,
)

console = Console()

DOC_TYPE_RU = {
    "marriage_record": "Брак (ЗАГС)",
    "birth_record": "Рождение (ЗАГС)",
    "death_record": "Смерть (ЗАГС)",
    "nkvd_case": "Следств. дело",
    "metric_book": "Метрика",
    "list_or_census": "Список/перепись",
    "certificate": "Справка",
    "letter": "Письмо",
    "cover_or_index": "Обложка/опись",
    "blank": "Пустая стр.",
    "other": "Прочее",
}


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def cmd_doctor(args: argparse.Namespace, cfg: AppConfig) -> int:
    """Self-diagnostic check for humans and AI agents."""
    checks: Dict[str, Any] = {
        "version": __version__,
        "python": platform.python_version(),
        "platform": sys.platform,
        "provider": cfg.provider,
        "model": cfg.effective_model(),
        "base_url": cfg.effective_base_url(),
        "db_path": str(cfg.db_path),
        "db_exists": cfg.db_path.exists(),
        "api_key_configured": bool(cfg.effective_api_key()) or cfg.provider == "ollama",
        "folder_id_configured": bool(cfg.folder_id) if cfg.provider == "yandex" else True,
        "pdf_renderer": None,
        "ok": True,
        "issues": [],
    }

    try:
        swift_bin = ensure_swift_renderer()
        if swift_bin:
            checks["pdf_renderer"] = f"swift-pdfkit ({swift_bin})"
        elif shutil.which("pdftoppm"):
            checks["pdf_renderer"] = f"pdftoppm ({shutil.which('pdftoppm')})"
        else:
            checks["ok"] = False
            checks["issues"].append("Не найден рендерер PDF: установите Xcode Command Line Tools (macOS) или poppler-utils (Linux).")
    except Exception as exc:
        checks["ok"] = False
        checks["issues"].append(f"Ошибка рендерера PDF: {exc}")

    if not checks["api_key_configured"]:
        checks["ok"] = False
        checks["issues"].append(
            f"Не задан API-ключ для провайдера '{cfg.provider}'. "
            f"Выполните: ./archivist config --provider {cfg.provider} --api-key ВАШ_КЛЮЧ"
        )
    if not checks["folder_id_configured"]:
        checks["ok"] = False
        checks["issues"].append(
            "Для провайдера 'yandex' не задан --folder-id (YANDEX_FOLDER_ID)."
        )

    if getattr(args, "json_out", False):
        _print_json(checks)
        return 0 if checks["ok"] else 1

    table = Table(title="Диагностика Archivision (doctor)", box=box.ROUNDED, show_header=False)
    table.add_column("Проверка", style="cyan")
    table.add_column("Статус")
    table.add_row("Python / ОС", f"{checks['python']} ({checks['platform']})")
    table.add_row("PDF-рендерер", f"[green]{checks['pdf_renderer']}[/green]" if checks["pdf_renderer"] else "[red]НЕ НАЙДЕН[/red]")
    table.add_row("Провайдер / Модель", f"{checks['provider']} · {checks['model']}")
    table.add_row("API-ключ", "[green]OK[/green]" if checks["api_key_configured"] else "[red]НЕ ЗАДАН[/red]")
    if cfg.provider == "yandex":
        table.add_row("Yandex Folder ID", "[green]OK[/green]" if checks["folder_id_configured"] else "[red]НЕ ЗАДАН[/red]")
    table.add_row("База SQLite", f"{checks['db_path']} ({'есть' if checks['db_exists'] else 'создастся при скане'})")
    table.add_row("Итог", "[bold green]ГОТОВ К РАБОТЕ[/bold green]" if checks["ok"] else "[bold yellow]ТРЕБУЕТСЯ НАСТРОЙКА[/bold yellow]")
    console.print(table)
    for issue in checks["issues"]:
        console.print(f"[yellow]• {issue}[/yellow]")
    return 0 if checks["ok"] else 1


def _parse_grid(grid_str: str) -> tuple[int, int]:
    parts = grid_str.lower().replace("х", "x").split("x")
    if len(parts) != 2:
        raise ValueError(f"Неверный формат сетки '{grid_str}', используйте например 2x2 или 3x5")
    return max(1, int(parts[0])), max(1, int(parts[1]))


def cmd_config(args: argparse.Namespace, cfg: AppConfig) -> int:
    changed = False
    if args.provider is not None:
        cfg.provider = resolve_provider_name(args.provider)
        if args.model is None:
            cfg.model = None  # reset model so new provider's default applies
        if args.base_url is None:
            cfg.base_url = None
        changed = True
    if args.api_key is not None:
        cfg.api_key = args.api_key.strip()
        changed = True
    if args.model is not None:
        cfg.model = resolve_model_name(args.model)
        changed = True
    if args.base_url is not None:
        cfg.base_url = args.base_url.strip() or None
        changed = True
    if args.folder_id is not None:
        cfg.folder_id = args.folder_id.strip() or None
        changed = True
    if args.gigachat_scope is not None:
        cfg.gigachat_scope = args.gigachat_scope.strip()
        changed = True
    if args.gigachat_verify_ssl is not None:
        cfg.gigachat_verify_ssl = args.gigachat_verify_ssl.lower() in ("1", "true", "yes", "on")
        changed = True
    if args.db is not None:
        cfg.db_path = Path(args.db).expanduser()
        changed = True
    if args.workers is not None:
        cfg.workers = max(1, int(args.workers))
        changed = True

    if changed:
        cfg.save()
        console.print("[green]Настройки сохранены.[/green]")

    eff_key = cfg.effective_api_key()
    if getattr(args, "json_out", False):
        _print_json(
            {
                "provider": cfg.provider,
                "model": cfg.effective_model(),
                "base_url": cfg.effective_base_url(),
                "api_key_set": bool(eff_key),
                "folder_id": cfg.folder_id,
                "gigachat_scope": cfg.gigachat_scope,
                "gigachat_verify_ssl": cfg.gigachat_verify_ssl,
                "db_path": str(cfg.db_path),
                "workers": cfg.workers,
            }
        )
        return 0

    masked = (
        (eff_key[:6] + "..." + eff_key[-4:])
        if eff_key and len(eff_key) > 12
        else ("установлен" if eff_key else "[red]НЕ ЗАДАН[/red]")
    )
    table = Table(title="Текущие настройки Archivision", box=box.ROUNDED, show_header=False)
    table.add_column("Параметр", style="cyan")
    table.add_column("Значение")
    table.add_row("Провайдер", f"[bold green]{cfg.provider}[/bold green] (доступны: {', '.join(PROVIDER_DEFAULTS.keys())})")
    table.add_row("Модель", cfg.effective_model())
    table.add_row("Base URL", cfg.effective_base_url() or "по умолчанию (Gemini Interactions API)")
    table.add_row("API-ключ", masked if cfg.provider != "ollama" else "[dim]не требуется (ollama)[/dim]")
    if cfg.provider == "yandex" or cfg.folder_id:
        table.add_row("Yandex Folder ID", cfg.folder_id or "[red]НЕ ЗАДАН[/red]")
    if cfg.provider == "gigachat":
        table.add_row("GigaChat Scope", cfg.gigachat_scope)
        table.add_row("GigaChat Verify SSL", str(cfg.gigachat_verify_ssl))
    table.add_row("База данных (SQLite)", str(cfg.db_path))
    table.add_row("Потоков распознавания", str(cfg.workers))
    table.add_row("Алиасы моделей", ", ".join(f"{k} -> {v}" for k, v in SUPPORTED_MODELS.items()))
    console.print(table)
    return 0


def cmd_scan(args: argparse.Namespace, cfg: AppConfig) -> int:
    target = Path(args.path).expanduser()
    if not target.exists():
        console.print(f"[red]Путь не найден:[/red] {target}")
        return 1

    provider = resolve_provider_name(args.provider) if args.provider else cfg.provider
    model = cfg.effective_model(override=args.model, provider=provider)
    workers = max(1, args.workers or cfg.workers)
    mode = args.mode

    if args.grid:
        cols, rows = _parse_grid(args.grid)
    elif mode == "zags":
        cols, rows = 3, 5
    elif mode == "single":
        cols, rows = 1, 1
    else:
        cols, rows = 2, 2

    inputs = discover_inputs(target)
    if not inputs:
        console.print(f"[yellow]Не найдено PDF или изображений в:[/yellow] {target}")
        return 1

    analyzer = create_analyzer(
        cfg,
        provider_override=provider,
        model_override=args.model,
        base_url_override=args.base_url,
        folder_id_override=args.folder_id,
    )
    db = ArchiveDB(cfg.db_path)

    console.print(
        Panel.fit(
            f"[bold cyan]Archivision v{__version__}[/bold cyan] · Автономное сканирование\n"
            f"Источник: [white]{target}[/white] ({len(inputs)} док.)\n"
            f"Провайдер: [bold green]{analyzer.provider_name}[/bold green] · Модель: [green]{analyzer.model}[/green]\n"
            f"Режим: [yellow]{mode}[/yellow] (сетка {cols}x{rows}) · Потоков: {workers}\n"
            f"База: [dim]{cfg.db_path}[/dim]",
            border_style="cyan",
        )
    )

    total_new_people = 0
    total_new_pages = 0

    try:
        for doc_idx, (kind, doc_path, files) in enumerate(inputs, start=1):
            if kind == "pdf":
                page_count, w, h = get_pdf_info(doc_path)
            else:
                page_count = len(files)

            doc_id = db.upsert_document(doc_path, total_pages=page_count, mode=mode, model=model)
            done_pages = set() if args.force else db.get_processed_pages(doc_id)

            start_p = max(1, args.start_page or 1)
            end_p = min(page_count, args.end_page or page_count)
            target_pages = [p for p in range(start_p, end_p + 1) if p not in done_pages]

            console.print(
                f"\n[bold][{doc_idx}/{len(inputs)}] {doc_path.name}[/bold] "
                f"({page_count} стр., уже в базе: {len(done_pages)}, осталось: {len(target_pages)})"
            )
            if not target_pages:
                db.mark_document_status(doc_id, "done")
                console.print("  [green]Уже полностью проиндексирован — пропускаю.[/green]")
                continue

            tmp_dir = Path(tempfile.mkdtemp(prefix="archivision_"))
            try:
                render_mode = "zags" if mode == "zags" else "full"
                with console.status("Рендеринг страниц..."):
                    if kind == "pdf":
                        all_batches = render_pdf_batches(
                            doc_path,
                            tmp_dir,
                            mode=render_mode,
                            cols=cols,
                            rows=rows,
                            start_page=start_p,
                            end_page=end_p,
                        )
                    else:
                        selected_files = files[start_p - 1 : end_p]
                        all_batches = stitch_images_to_batches(
                            selected_files, tmp_dir, cols=cols, rows=rows, start_page=start_p
                        )

                # Filter out batches where all pages are already done
                pending_batches: List[RenderedBatch] = [
                    b for b in all_batches if any(p not in done_pages for p in b.page_numbers)
                ]

                with Progress(
                    SpinnerColumn(),
                    TextColumn("[progress.description]{task.description}"),
                    BarColumn(),
                    MofNCompleteColumn(),
                    TimeElapsedColumn(),
                    TimeRemainingColumn(),
                    console=console,
                ) as progress:
                    task = progress.add_task("Распознавание", total=len(pending_batches))

                    def _process_one(batch: RenderedBatch):
                        pages = analyzer.analyze_batch(
                            batch.image_path,
                            batch.page_numbers,
                            doc_title=doc_path.name,
                            mode=render_mode,
                        )
                        return batch, pages

                    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                        futures = [pool.submit(_process_one, b) for b in pending_batches]
                        for fut in concurrent.futures.as_completed(futures):
                            try:
                                batch, pages = fut.result()
                                for page_obj in pages:
                                    db.save_page_analysis(doc_id, doc_path.name, page_obj)
                                    total_new_pages += 1
                                    total_new_people += len(page_obj.people)
                                progress.advance(task)
                            except KeyboardInterrupt:
                                raise
                            except Exception as exc:
                                console.print(f"  [red]Ошибка пачки:[/red] {exc}")
                                progress.advance(task)

                if len(db.get_processed_pages(doc_id)) >= page_count:
                    db.mark_document_status(doc_id, "done")
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)
    except KeyboardInterrupt:
        console.print("\n[yellow]Остановлено пользователем. Прогресс сохранён в базе — можно продолжить тем же запуском.[/yellow]")
        return 130
    finally:
        db.close()

    console.print(
        f"\n[bold green]Готово![/bold green] Обработано страниц: [cyan]{total_new_pages}[/cyan], "
        f"извлечено записей о людях: [cyan]{total_new_people}[/cyan]."
    )
    return 0


def cmd_search(args: argparse.Namespace, cfg: AppConfig) -> int:
    db = ArchiveDB(cfg.db_path)
    try:
        if args.fulltext:
            hits = db.search_fulltext(args.query, limit=args.limit)
            if getattr(args, "json_out", False):
                _print_json(hits)
                return 0
            if not hits:
                console.print(f"[yellow]По полнотекстовому запросу «{args.query}» ничего не найдено.[/yellow]")
                return 0
            table = Table(title=f"Полнотекстовый поиск: «{args.query}» ({len(hits)})", box=box.ROUNDED)
            table.add_column("Док #", style="dim", justify="right")
            table.add_column("Документ / Стр.", style="cyan")
            table.add_column("Тип / Дата")
            table.add_column("Откуда (места)", style="green")
            table.add_column("Суть / Люди")
            for h in hits:
                dtype = DOC_TYPE_RU.get(h["doc_type"], h["doc_type"])
                when = h["date_text"] or str(h["year"] or "")
                table.add_row(
                    str(h["doc_id"]),
                    f"{h['doc_title']}\n[bold]стр. {h['page_number']}[/bold]",
                    f"{dtype}\n{when}",
                    (h["places"] or "—")[:60],
                    (h["summary"] or h["people_text"] or "")[:120],
                )
            console.print(table)
            return 0

        rows = db.search_people(
            args.query,
            fuzzy=args.fuzzy,
            year_from=args.year_from,
            year_to=args.year_to,
            doc_type=args.doc_type,
            place=args.place,
            limit=args.limit,
        )
        if getattr(args, "json_out", False):
            _print_json(rows)
            return 0
        if not rows:
            hint = "" if args.fuzzy else " Попробуйте с флагом --fuzzy или --fulltext."
            console.print(f"[yellow]Ничего не найдено по запросу «{args.query}».{hint}[/yellow]")
            return 0

        table = Table(
            title=f"Результаты поиска: «{args.query}» ({len(rows)} совпадений)",
            box=box.ROUNDED,
            show_lines=True,
        )
        table.add_column("ID / Стр.", style="cyan", no_wrap=True)
        table.add_column("Кто", style="bold white")
        table.add_column("Что / Дата", style="magenta")
        table.add_column("Откуда", style="green")
        table.add_column("Документ / Детали")

        for r in rows:
            fio = " ".join(x for x in [r["surname"], r["given_name"], r["patronymic"]] if x)
            if r["alt_surname"]:
                fio += f" [dim]({r['alt_surname']})[/dim]"
            meta_who = ", ".join(x for x in [r["role"], r["birth_or_age"], r["nationality"]] if x)
            who_cell = f"{fio}\n[dim]{meta_who}[/dim]" if meta_who else fio

            dtype = DOC_TYPE_RU.get(r["doc_type"], r["doc_type"])
            when = r["date_text"] or str(r["year"] or "")
            act = f"№ {r['act_or_case_number']}" if r["act_or_case_number"] else ""
            what_cell = "\n".join(x for x in [dtype, when, act] if x)

            places = json.loads(r["places_json"] or "[]")
            where_cell = r["origin_or_address"] or ", ".join(places[:3]) or "—"

            doc_cell = f"[cyan]{r['doc_title']}[/cyan]\n{(r['occupation_or_notes'] or r['summary'] or '')[:100]}"
            table.add_row(f"#{r['doc_id']} p.{r['page_number']}", who_cell, what_cell, where_cell, doc_cell)

        console.print(table)
        return 0
    finally:
        db.close()


def cmd_show(args: argparse.Namespace, cfg: AppConfig) -> int:
    db = ArchiveDB(cfg.db_path)
    try:
        detail = db.get_page_detail(args.doc_id, args.page)
        if not detail:
            if getattr(args, "json_out", False):
                _print_json({"error": "not_found"})
                return 1
            console.print(f"[red]Страница doc_id={args.doc_id}, page={args.page} не найдена в базе.[/red]")
            return 1
        if getattr(args, "json_out", False):
            _print_json(detail)
            return 0

        dtype = DOC_TYPE_RU.get(detail["doc_type"], detail["doc_type"])
        header = (
            f"[bold cyan]{detail['doc_title']}[/bold cyan] · Страница [bold yellow]{detail['page_number']}[/bold yellow]\n"
            f"Файл: [dim]{detail['doc_path']}[/dim]\n"
            f"Что: [magenta]{dtype}[/magenta] · Дата: {detail['date_text'] or detail['year'] or '—'} · "
            f"Акт/дело: {detail['act_or_case_number'] or '—'} · Шифр: {detail['archive_ref'] or '—'}\n"
            f"Откуда: [green]{', '.join(detail['places']) or '—'}[/green]\n"
            f"Уверенность: {detail['confidence']}\n\n"
            f"[white]{detail['summary']}[/white]"
        )
        console.print(Panel(header, title="Карточка страницы", border_style="cyan"))

        if detail["people"]:
            t = Table(title="Люди на странице", box=box.SIMPLE_HEAVY)
            t.add_column("Фамилия")
            t.add_column("До брака / вар.")
            t.add_column("Имя Отчество")
            t.add_column("Роль")
            t.add_column("Возраст / г.р.")
            t.add_column("Откуда / примечания")
            for p in detail["people"]:
                notes = " · ".join(x for x in [p["origin_or_address"], p["nationality"], p["occupation_or_notes"]] if x)
                t.add_row(
                    p["surname"] or "—",
                    p["alt_surname"] or "—",
                    f"{p['given_name']} {p['patronymic']}".strip() or "—",
                    p["role"] or "—",
                    p["birth_or_age"] or "—",
                    notes or "—",
                )
            console.print(t)
        return 0
    finally:
        db.close()


def cmd_docs(args: argparse.Namespace, cfg: AppConfig) -> int:
    db = ArchiveDB(cfg.db_path)
    try:
        docs = db.list_documents()
        if getattr(args, "json_out", False):
            _print_json(docs)
            return 0
        if not docs:
            console.print("[yellow]База пока пуста. Запустите: archivist scan <путь_к_pdf>[/yellow]")
            return 0
        table = Table(title=f"Документы в базе ({len(docs)})", box=box.ROUNDED)
        table.add_column("ID", justify="right", style="cyan")
        table.add_column("Файл")
        table.add_column("Страниц", justify="right")
        table.add_column("Людей", justify="right", style="green")
        table.add_column("Статус")
        table.add_column("Модель", style="dim")
        for d in docs:
            st = "[green]done[/green]" if d["status"] == "done" else f"[yellow]{d['status']}[/yellow]"
            table.add_row(
                str(d["id"]),
                d["title"],
                f"{d['scanned_pages']}/{d['total_pages']}",
                str(d["people_count"]),
                st,
                d["model"],
            )
        console.print(table)
        return 0
    finally:
        db.close()


def cmd_stats(args: argparse.Namespace, cfg: AppConfig) -> int:
    db = ArchiveDB(cfg.db_path)
    try:
        st = db.get_stats()
        if getattr(args, "json_out", False):
            _print_json(st)
            return 0
        console.print(
            Panel.fit(
                f"Документов: [bold cyan]{st['documents']}[/bold cyan]\n"
                f"Проиндексировано страниц: [bold cyan]{st['pages']}[/bold cyan]\n"
                f"Записей о людях: [bold green]{st['people']}[/bold green]\n"
                f"База: [dim]{cfg.db_path}[/dim]",
                title="Статистика архива",
                border_style="green",
            )
        )
        if st["by_type"]:
            t = Table(title="По типам документов", box=box.SIMPLE)
            t.add_column("Тип")
            t.add_column("Страниц", justify="right")
            for k, v in st["by_type"]:
                t.add_row(DOC_TYPE_RU.get(k, k), str(v))
            console.print(t)
        if st["by_year"]:
            t2 = Table(title="По годам", box=box.SIMPLE)
            t2.add_column("Год")
            t2.add_column("Страниц", justify="right")
            for y, v in st["by_year"]:
                t2.add_row(str(y), str(v))
            console.print(t2)
        return 0
    finally:
        db.close()


def cmd_export(args: argparse.Namespace, cfg: AppConfig) -> int:
    db = ArchiveDB(cfg.db_path)
    try:
        rows = db.export_all_rows()
        if not rows:
            console.print("[yellow]База пуста — нечего экспортировать.[/yellow]")
            return 1
        out = Path(args.output)
        fmt = args.format.lower()
        if fmt == "csv":
            path = export_csv(rows, out)
        elif fmt == "json":
            path = export_json(rows, out)
        elif fmt == "html":
            path = export_html(rows, out)
        else:
            console.print(f"[red]Неизвестный формат:[/red] {fmt}")
            return 1
        console.print(f"[green]Экспортировано {len(rows)} строк в:[/green] {path}")
        return 0
    finally:
        db.close()


def cmd_ui(args: argparse.Namespace, cfg: AppConfig) -> int:
    from .web_ui import run_web_ui

    run_web_ui(
        db_path=cfg.db_path,
        host=args.host,
        port=args.port,
        open_browser=not args.no_browser,
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="archivist",
        description="Archivision — автономный разбор старых архивных документов (Кто / Что / Откуда).",
    )
    parser.add_argument("--db", help="Путь к базе SQLite (по умолчанию ~/.archivision/archive.db)")
    parser.add_argument("--json", dest="json_out", action="store_true", help="Вывод в формате JSON (удобно для ИИ-агентов и скриптов)")
    sub = parser.add_subparsers(dest="command")

    # doctor
    p_doc = sub.add_parser("doctor", help="Проверить окружение, PDF-рендерер, провайдера и API-ключ")
    p_doc.add_argument("--json", dest="json_out", action="store_true", help="Вывод в JSON")

    # ui
    p_ui = sub.add_parser("ui", help="Запустить локальный веб-интерфейс (картинка слева, редактируемая таблица справа)")
    p_ui.add_argument("--host", default="127.0.0.1", help="Хост (по умолчанию 127.0.0.1)")
    p_ui.add_argument("--port", type=int, default=8765, help="Порт (по умолчанию 8765)")
    p_ui.add_argument("--no-browser", action="store_true", help="Не открывать браузер автоматически")

    # config
    p_cfg = sub.add_parser("config", help="Показать или сохранить настройки (провайдер, API-ключ, модель, потоки)")
    p_cfg.add_argument("--json", dest="json_out", action="store_true", help="Вывод в JSON")
    p_cfg.add_argument("--provider", help="Провайдер: gemini | openai | openrouter | ollama | gigachat (sber) | yandex (alice)")
    p_cfg.add_argument("--api-key", help="API-ключ (или Authorization Key для GigaChat)")
    p_cfg.add_argument("--model", help="Модель (hydrogen, flash-lite, neon, gpt-4o-mini, GigaChat-2-Max, qwen3.6-35b-a3b...)")
    p_cfg.add_argument("--base-url", help="Свой OpenAI-совместимый Base URL (например https://openrouter.ai/api/v1)")
    p_cfg.add_argument("--folder-id", help="Yandex Cloud Folder ID (для провайдера yandex / alice)")
    p_cfg.add_argument("--gigachat-scope", help="Scope для GigaChat: GIGACHAT_API_PERS | GIGACHAT_API_B2B | GIGACHAT_API_CORP")
    p_cfg.add_argument("--gigachat-verify-ssl", help="Проверка SSL для GigaChat: true | false (по умолчанию false)")
    p_cfg.add_argument("--workers", type=int, help="Количество параллельных потоков")
    p_cfg.add_argument("--db", help="Путь к файлу SQLite")

    # scan
    p_scan = sub.add_parser("scan", help="Автономно просканировать PDF или папку со сканами")
    p_scan.add_argument("path", help="Путь к PDF-файлу, картинке или папке")
    p_scan.add_argument("--mode", choices=["auto", "full", "zags", "single"], default="auto",
                        help="Режим: auto/full (2x2 полные стр.), zags (3x5 шапки ЗАГС), single (по 1 стр.)")
    p_scan.add_argument("--grid", help="Своя сетка контакт-листа, например 2x2, 3x5, 1x1")
    p_scan.add_argument("--provider", help="Переопределить провайдер (gemini | openai | openrouter | ollama | gigachat | yandex)")
    p_scan.add_argument("--model", help="Переопределить модель")
    p_scan.add_argument("--base-url", help="Переопределить Base URL (для любых OpenAI-совместимых API)")
    p_scan.add_argument("--folder-id", help="Переопределить Yandex Folder ID")
    p_scan.add_argument("--workers", type=int, help="Число параллельных запросов к API")
    p_scan.add_argument("--start-page", type=int, help="Начать со страницы N")
    p_scan.add_argument("--end-page", type=int, help="Закончить на странице N")
    p_scan.add_argument("--force", action="store_true", help="Пересканировать уже обработанные страницы")

    # search
    p_search = sub.add_parser("search", help="Поиск по людям, фамилиям, местам или всему тексту")
    p_search.add_argument("query", help="Фамилия, имя, место или фраза")
    p_search.add_argument("--fuzzy", action="store_true", help="Нечёткий поиск (опечатки/разница в 1 букву)")
    p_search.add_argument("--fulltext", "-t", action="store_true", help="Полнотекстовый поиск по местам и описанию")
    p_search.add_argument("--year-from", type=int, help="Год от")
    p_search.add_argument("--year-to", type=int, help="Год до")
    p_search.add_argument("--type", dest="doc_type", help="Фильтр по типу документа (marriage_record, nkvd_case...)")
    p_search.add_argument("--place", help="Фильтр по месту/городу/селу")
    p_search.add_argument("--limit", type=int, default=100, help="Максимум результатов")
    p_search.add_argument("--json", dest="json_out", action="store_true", help="Вывод в JSON")

    # show
    p_show = sub.add_parser("show", help="Показать полную карточку страницы (кто, что, откуда)")
    p_show.add_argument("doc_id", type=int, help="ID документа (из команды docs)")
    p_show.add_argument("page", type=int, help="Номер страницы")
    p_show.add_argument("--json", dest="json_out", action="store_true", help="Вывод в JSON")

    # docs & stats
    p_docs = sub.add_parser("docs", help="Список документов в базе")
    p_docs.add_argument("--json", dest="json_out", action="store_true", help="Вывод в JSON")
    p_stats = sub.add_parser("stats", help="Статистика базы")
    p_stats.add_argument("--json", dest="json_out", action="store_true", help="Вывод в JSON")

    # export
    p_exp = sub.add_parser("export", help="Экспорт базы в CSV (Excel), JSON или HTML")
    p_exp.add_argument("--format", "-f", choices=["csv", "json", "html"], default="html", help="Формат экспорта")
    p_exp.add_argument("--output", "-o", required=True, help="Путь к выходному файлу")

    return parser


def run_interactive(parser: argparse.ArgumentParser, cfg: AppConfig) -> int:
    console.print(
        Panel.fit(
            f"[bold cyan]Archivision v{__version__}[/bold cyan] — интерактивная консоль архивиста\n"
            "Команды:\n"
            "  [green]scan <путь>[/green] [--mode zags|full|single]   — разобрать PDF или папку\n"
            "  [green]search <запрос>[/green] [--fuzzy] [--fulltext] — найти людей / места\n"
            "  [green]docs[/green] / [green]stats[/green] / [green]show <id> <стр>[/green]        — просмотр базы\n"
            "  [green]export -f html -o report.html[/green]         — выгрузка в HTML/CSV/JSON\n"
            "  [green]config --api-key ...[/green]                  — настройки\n"
            "  [dim]exit / quit — выход[/dim]",
            border_style="cyan",
        )
    )
    while True:
        try:
            line = console.input("[bold cyan]archivist>[/bold cyan] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\nДо встречи!")
            return 0
        if not line:
            continue
        if line.lower() in ("exit", "quit", "q"):
            return 0
        try:
            tokens = shlex.split(line)
            args = parser.parse_args(tokens)
            dispatch(args, AppConfig.load())
        except SystemExit:
            continue
        except Exception as exc:
            console.print(f"[red]Ошибка:[/red] {exc}")


def dispatch(args: argparse.Namespace, cfg: AppConfig) -> int:
    if getattr(args, "db", None):
        cfg.db_path = Path(args.db).expanduser()
    cmd = args.command
    if cmd == "doctor":
        return cmd_doctor(args, cfg)
    if cmd == "ui":
        return cmd_ui(args, cfg)
    if cmd == "config":
        return cmd_config(args, cfg)
    if cmd == "scan":
        return cmd_scan(args, cfg)
    if cmd == "search":
        return cmd_search(args, cfg)
    if cmd == "show":
        return cmd_show(args, cfg)
    if cmd == "docs":
        return cmd_docs(args, cfg)
    if cmd == "stats":
        return cmd_stats(args, cfg)
    if cmd == "export":
        return cmd_export(args, cfg)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    cfg = AppConfig.load()
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        return run_interactive(parser, cfg)
    args = parser.parse_args(argv)
    if not args.command:
        return run_interactive(parser, cfg)
    return dispatch(args, cfg)


if __name__ == "__main__":
    raise SystemExit(main())
