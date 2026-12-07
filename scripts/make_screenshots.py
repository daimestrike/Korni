from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PIL import Image, ImageDraw, ImageFont
from rich.console import Console
from rich.terminal_theme import MONOKAI

import archivision.cli as cli_mod
from archivision.config import AppConfig
from archivision.db import ArchiveDB
from archivision.models import PageAnalysis, PersonEntry

OUT_DIR = ROOT / "docs" / "screenshots"
OUT_DIR.mkdir(parents=True, exist_ok=True)


def seed_demo_db(db_path: Path) -> None:
    if db_path.exists():
        db_path.unlink()
    db = ArchiveDB(db_path)

    # 1. Odessa 1937 R-8085-9-56
    d1 = db.upsert_document(
        Path("/archive/odessa/ДАОО_Р-8085-9-56_Шлюб_Іллічівський_1937.pdf"),
        total_pages=345,
        mode="zags",
        model="gemini-4-hydrogen",
        fingerprint="demo_9_56",
    )
    db.save_page_analysis(
        d1,
        "ДАОО_Р-8085-9-56_Шлюб_Іллічівський_1937.pdf",
        PageAnalysis(
            page_number=215,
            doc_type="marriage_record",
            date_text="18.02.1937",
            year=1937,
            act_or_case_number="207",
            archive_ref="ДАОО ф. Р-8085, оп. 9, д. 56",
            places=["Одесса", "Ильичёвский район", "ул. Средняя 19", "Кроватный з-д им. Хворостина"],
            people=[
                PersonEntry(
                    surname="Бас",
                    alt_surname="Бас",
                    given_name="Алексей",
                    patronymic="Кондратьевич",
                    role="жених",
                    birth_or_age="24 года",
                    nationality="украинец",
                    origin_or_address="г. Одесса, ул. Средняя 19",
                    occupation_or_notes="слесарь, Кроватный з-д им. Хворостина",
                ),
                PersonEntry(
                    surname="Бас",
                    alt_surname="Кузьмина",
                    given_name="Елена",
                    patronymic="Васильевна",
                    role="невеста",
                    birth_or_age="23 года",
                    nationality="русская",
                    origin_or_address="г. Одесса, ул. Средняя 19",
                    occupation_or_notes="фрезеровщица, Кроватный з-д им. Хворостина",
                ),
            ],
            summary="Актовая запись № 207 о браке Бас Алексея Кондратьевича и Кузьминой Елены Васильевны (Ильичёвский ЗАГС г. Одессы, 18.02.1937).",
            confidence="high",
        ),
    )
    db.mark_document_status(d1, "done")

    # 2. Odessa 1937 R-8085-9-60
    d2 = db.upsert_document(
        Path("/archive/odessa/ДАОО_Р-8085-9-60_Шлюб_Іллічівський_1937.pdf"),
        total_pages=307,
        mode="zags",
        model="gemini-4-hydrogen",
        fingerprint="demo_9_60",
    )
    db.save_page_analysis(
        d2,
        "ДАОО_Р-8085-9-60_Шлюб_Іллічівський_1937.pdf",
        PageAnalysis(
            page_number=229,
            doc_type="marriage_record",
            date_text="03.11.1937",
            year=1937,
            act_or_case_number="1498",
            archive_ref="ДАОО ф. Р-8085, оп. 9, д. 60",
            places=["Одесса", "Ильичёвский район"],
            people=[
                PersonEntry(
                    surname="Басс",
                    alt_surname="Басс",
                    given_name="Василий",
                    patronymic="Кондратьевич",
                    role="жених",
                    birth_or_age="23 года",
                    nationality="украинец",
                    origin_or_address="г. Одесса, Ильичёвский р-н",
                ),
                PersonEntry(
                    surname="Басс",
                    alt_surname="Шапошникова",
                    given_name="Пелагея",
                    patronymic="Семёновна",
                    role="невеста",
                    nationality="украинка",
                    origin_or_address="г. Одесса, Ильичёвский р-н",
                ),
            ],
            summary="Актовая запись № 1498 о браке Басс Василия Кондратьевича и Шапошниковой Пелагеи Семёновны (03.11.1937).",
            confidence="high",
        ),
    )
    db.mark_document_status(d2, "done")

    # 3. Odessa 1936 R-8085-9-37
    d3 = db.upsert_document(
        Path("/archive/odessa/ДАОО_Р-8085-9-37_Шлюб_Іллічівський_1936.pdf"),
        total_pages=210,
        mode="zags",
        model="gemini-4-hydrogen",
        fingerprint="demo_9_37",
    )
    db.save_page_analysis(
        d3,
        "ДАОО_Р-8085-9-37_Шлюб_Іллічівський_1936.pdf",
        PageAnalysis(
            page_number=148,
            doc_type="marriage_record",
            date_text="26.08.1936",
            year=1936,
            act_or_case_number="1341",
            archive_ref="ДАОО ф. Р-8085, оп. 9, д. 37",
            places=["Одесса", "Ильичёвский район"],
            people=[
                PersonEntry(
                    surname="Бас",
                    alt_surname="Бас",
                    given_name="Исаак",
                    patronymic="Мойсеевич",
                    role="жених",
                    nationality="еврей",
                    origin_or_address="г. Одесса",
                ),
                PersonEntry(
                    surname="Шаргородская",
                    alt_surname="Шаргородская",
                    given_name="Добриш",
                    patronymic="Ароновна",
                    role="невеста",
                    nationality="еврейка",
                    origin_or_address="г. Одесса",
                ),
            ],
            summary="Актовая запись № 1341 о браке Бас Исаака Мойсеевича и Шаргородской Добриш Ароновны (26.08.1936).",
            confidence="high",
        ),
    )
    db.mark_document_status(d3, "done")

    # 4. Kherson NKVD 1937
    d4 = db.upsert_document(
        Path("/archive/kherson/f_P-4033_5_969.pdf"),
        total_pages=65,
        mode="full",
        model="GigaChat-2-Max",
        fingerprint="demo_kherson",
    )
    db.save_page_analysis(
        d4,
        "f_P-4033_5_969.pdf",
        PageAnalysis(
            page_number=30,
            doc_type="nkvd_case",
            date_text="27.10.1937",
            year=1937,
            act_or_case_number="678",
            archive_ref="ДАХО ф. Р-4033, оп. 5, д. 969",
            places=["с. Зелёное", "с. Ушкалка", "Большелепетихский район", "Николаевская область"],
            people=[
                PersonEntry(
                    surname="Шум",
                    given_name="Максим",
                    patronymic="Потапович",
                    role="обвиняемый",
                    birth_or_age="1884 г.р.",
                    nationality="украинец",
                    origin_or_address="с. Зелёное / с. Ушкалка, Б.-Лепетихский р-н",
                    occupation_or_notes="бухгалтер рыбколхоза, ст. 54-10 УК УССР",
                ),
                PersonEntry(
                    surname="Богатюк",
                    alt_surname="Багатюк",
                    given_name="Иван",
                    role="упомянутый",
                    origin_or_address="с. Зелёное",
                ),
            ],
            summary="Протокол допроса свидетеля по делу № 678 Шума Максима Потаповича (с. Зелёное, 1937 г.).",
            confidence="high",
        ),
    )
    db.mark_document_status(d4, "done")

    # 5. Zaporozhye NKVD 1937
    d5 = db.upsert_document(
        Path("/archive/zaporozhye/ДАЗО_Р-5747-3-11254_1937.pdf"),
        total_pages=46,
        mode="full",
        model="gpt://b1g.../qwen3.6-35b-a3b",
        fingerprint="demo_zaporozhye",
    )
    db.save_page_analysis(
        d5,
        "ДАЗО_Р-5747-3-11254_1937.pdf",
        PageAnalysis(
            page_number=9,
            doc_type="nkvd_case",
            date_text="17.12.1937",
            year=1937,
            act_or_case_number="51395",
            archive_ref="ДАЗО ф. Р-5747, оп. 3, д. 11254",
            places=["г. Запорожье", "ул. Столярная 75", "с. Кадагай, Крымская АССР", "завод им. Баранова"],
            people=[
                PersonEntry(
                    surname="Классен",
                    given_name="Абрам",
                    patronymic="Абрамович",
                    role="обвиняемый",
                    birth_or_age="15.12.1885",
                    nationality="немец",
                    origin_or_address="уроженец с. Кадагай (Крым), жил в г. Запорожье, ул. Столярная 75",
                    occupation_or_notes="бухгалтер ОКС завода им. Баранова; реабилитирован 25.01.1958",
                ),
            ],
            summary="Анкета арестованного Классена Абрама Абрамовича (1885 г.р., г. Запорожье, дело № 51395).",
            confidence="high",
        ),
    )
    db.mark_document_status(d5, "done")
    db.close()


def capture_svg(commands: list[list[str]], db_path: Path, title: str, out_svg: Path, width: int = 118) -> None:
    rec = Console(record=True, width=width, force_terminal=True, color_system="truecolor")
    cli_mod.console = rec
    parser = cli_mod.build_parser()
    cfg = AppConfig(provider="gemini", api_key="AIzaSyDemoKey1234567890", db_path=db_path)

    for argv in commands:
        cmd_str = " ".join(argv)
        rec.print(f"[bold green]➜[/bold green] [bold cyan]korni[/bold cyan] [white]./archivist {cmd_str}[/white]")
        args = parser.parse_args(argv)
        cli_mod.dispatch(args, cfg)
        rec.print()

    rec.save_svg(str(out_svg), title=title, theme=MONOKAI)


def make_hero_banner_png(scan_jpg: Path, out_png: Path) -> None:
    """Create a crisp 1600x820 promo banner: real 1937 scan (left) -> structured terminal output (right)."""
    W, H = 1600, 820
    bg = Image.new("RGB", (W, H), (15, 20, 28))
    draw = ImageDraw.Draw(bg)

    font_path = "/System/Library/Fonts/Menlo.ttc"
    f_title = ImageFont.truetype(font_path, 28)
    f_sub = ImageFont.truetype(font_path, 16)
    f_term = ImageFont.truetype(font_path, 15)
    f_small = ImageFont.truetype(font_path, 13)

    # Top header
    draw.text((40, 26), "ARCHIVISION / KORNI", fill=(56, 189, 248), font=f_title)
    draw.text(
        (40, 62),
        "Автономный разбор старых архивов по API: Кто · Что · Откуда  (Gemini · OpenAI · GigaChat · Яндекс/Алиса · Ollama)",
        fill=(148, 163, 184),
        font=f_sub,
    )

    # Left card: original 1937 handwritten scan
    left_box = (40, 108, 760, 770)
    draw.rounded_rectangle(left_box, radius=14, fill=(24, 31, 44), outline=(51, 65, 85), width=2)
    draw.text((60, 122), "БЫЛО: рукописный скан (ДАОО Р-8085-9-56, 1937, стр. 215)", fill=(250, 204, 21), font=f_sub)

    if scan_jpg.exists():
        with Image.open(scan_jpg) as im:
            im = im.convert("RGB")
            # Crop right half (main marriage record) + slightly left for rich visual context
            cw, ch = im.size
            crop = im.crop((int(cw * 0.48), 0, cw, ch))
            crop.thumbnail((680, 580))
            bg.paste(crop, (60, 160))

    draw.text(
        (60, 735),
        "105 книг · 25 058 страниц без OCR · рукописный курсив",
        fill=(148, 163, 184),
        font=f_small,
    )

    # Arrow in middle
    draw.text((776, 415), "➜", fill=(56, 189, 248), font=f_title)

    # Right card: macOS dark terminal window
    right_box = (820, 108, 1560, 770)
    draw.rounded_rectangle(right_box, radius=14, fill=(22, 24, 32), outline=(56, 189, 248), width=2)
    # Title bar + traffic lights
    draw.rounded_rectangle((820, 108, 1560, 146), radius=14, fill=(32, 36, 48))
    draw.rectangle((820, 134, 1560, 146), fill=(32, 36, 48))
    for idx, col in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        cx = 842 + idx * 22
        draw.ellipse((cx - 6, 121, cx + 6, 133), fill=col)
    draw.text((1085, 118), "archivist — zsh", fill=(148, 163, 184), font=f_small)

    lines = [
        ("$ ./archivist search Бас", (56, 189, 248)),
        ("", (200, 200, 200)),
        ("Найдено 4 совпадения (Бас + Басс + девичьи фамилии):", (74, 222, 128)),
        ("──────────────────────────────────────────────────────────────────", (71, 85, 105)),
        ("#1 p.215  Бас Алексей Кондратьевич (жених, 24 г., укр.)", (248, 250, 252)),
        ("          Брак · 18.02.1937 · Акт № 207 · Одесса, Средняя 19", (148, 163, 184)),
        ("          Слесарь, Кроватный з-д им. Хворостина", (148, 163, 184)),
        ("", (200, 200, 200)),
        ("#1 p.215  Бас (Кузьмина) Елена Васильевна (невеста, 23 г., рус.)", (248, 250, 252)),
        ("          Брак · 18.02.1937 · Акт № 207 · Одесса, Средняя 19", (148, 163, 184)),
        ("", (200, 200, 200)),
        ("#2 p.229  Басс Василий Кондратьевич (жених, 23 г., укр.)", (250, 204, 21)),
        ("          Брак · 03.11.1937 · Акт № 1498 · Одесса, Ильичёвский р-н", (148, 163, 184)),
        ("          Жена: Шапошникова (Басс) Пелагея Семёновна", (148, 163, 184)),
        ("", (200, 200, 200)),
        ("#3 p.148  Бас Исаак Мойсеевич (жених, еврей)", (248, 250, 252)),
        ("          Брак · 26.08.1936 · Акт № 1341 · Одесса, Ильичёвский р-н", (148, 163, 184)),
        ("──────────────────────────────────────────────────────────────────", (71, 85, 105)),
        ("$ ./archivist search Богатюк --fuzzy", (56, 189, 248)),
        ("#4 p.30   Богатюк (Багатюк) Иван · ДАХО Р-4033-5-969 (1937)", (74, 222, 128)),
        ("          с. Зелёное, Большелепетихский р-н · дело НКВД № 678", (148, 163, 184)),
        ("", (200, 200, 200)),
        ("$ ./archivist export -f html -o index.html", (56, 189, 248)),
        ("✔ Экспортировано в index.html (поиск + SQLite FTS5)", (74, 222, 128)),
    ]

    y = 166
    for text, color in lines:
        if text:
            draw.text((842, y), text, fill=color, font=f_term)
        y += 24 if text else 12

    bg.save(out_png, "PNG", optimize=True)


def main() -> None:
    tmp_db = Path(tempfile.gettempdir()) / "archivision_demo.db"
    seed_demo_db(tmp_db)

    svg1 = OUT_DIR / "01_search_bas.svg"
    svg2 = OUT_DIR / "02_page_card.svg"
    svg3 = OUT_DIR / "03_docs_stats_config.svg"

    capture_svg(
        [["search", "Бас"], ["search", "Богатюк", "--fuzzy"]],
        tmp_db,
        title="Archivision — Поиск по фамилиям (Бас/Басс + нечёткий поиск)",
        out_svg=svg1,
    )
    capture_svg(
        [["show", "1", "215"]],
        tmp_db,
        title="Archivision — Карточка страницы (Кто / Что / Откуда)",
        out_svg=svg2,
    )
    capture_svg(
        [["docs"], ["stats"], ["config"]],
        tmp_db,
        title="Archivision — Документы, статистика и провайдеры ИИ",
        out_svg=svg3,
    )

    scan_sample = Path("/Users/ivanpopov/.gemini/antigravity/brain/ffb04c32-fc44-4433-83b9-5d7dcd3295a1/scratch/p215.jpg")
    hero_png = OUT_DIR / "00_hero_banner.png"
    make_hero_banner_png(scan_sample, hero_png)

    # Also try converting SVGs to PNG via qlmanage for easy preview
    for svg in (svg1, svg2, svg3):
        try:
            subprocess.run(["qlmanage", "-t", "-s", "1600", "-o", str(OUT_DIR), str(svg)],
                           capture_output=True, timeout=15)
            gen = OUT_DIR / f"{svg.name}.png"
            target = OUT_DIR / f"{svg.stem}.png"
            if gen.exists():
                shutil.move(str(gen), str(target))
        except Exception:
            pass

    print("Generated screenshots:")
    for p in sorted(OUT_DIR.iterdir()):
        print(" -", p.name, f"({p.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
