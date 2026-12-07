from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from archivision.analyzer import (
    GigaChatArchiveAnalyzer,
    OpenAICompatibleAnalyzer,
    YandexArchiveAnalyzer,
    build_multipart_form_data,
    create_analyzer,
    extract_json_block,
)
from archivision.config import AppConfig, resolve_provider_name
from archivision.db import ArchiveDB, levenshtein_max1, normalize_surname
from archivision.exporter import export_csv, export_html, export_json
from archivision.models import PageAnalysis, PersonEntry
from archivision.pdf_renderer import ensure_swift_renderer, stitch_images_to_batches
from PIL import Image


class TestArchivisionCore(unittest.TestCase):
    def test_surname_normalization(self) -> None:
        self.assertEqual(normalize_surname("Бас"), normalize_surname("Басс"))
        self.assertEqual(normalize_surname("Басъ"), normalize_surname("Бас"))
        self.assertEqual(normalize_surname("Кіндрат"), normalize_surname("Киндрат"))
        self.assertTrue(levenshtein_max1(normalize_surname("Богатюк"), normalize_surname("Багатюк")))
        self.assertFalse(levenshtein_max1(normalize_surname("Бас"), normalize_surname("Иванов")))

    def test_db_checkpoint_search_and_export(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            fake_pdf = td_path / "r8085_1937.pdf"
            fake_pdf.write_bytes(b"%PDF-1.4 sample")

            db = ArchiveDB(td_path / "test.db")
            doc_id = db.upsert_document(fake_pdf, total_pages=300, mode="zags", model="gemini-4-hydrogen")

            page = PageAnalysis(
                page_number=229,
                doc_type="marriage_record",
                date_text="03.11.1937",
                year=1937,
                act_or_case_number="1498",
                archive_ref="ДАОО Р-8085-9-60",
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
                        origin_or_address="г. Одесса",
                    ),
                    PersonEntry(
                        surname="Басс",
                        alt_surname="Шапошникова",
                        given_name="Пелагея",
                        patronymic="Семёновна",
                        role="невеста",
                        nationality="украинка",
                    ),
                ],
                summary="Запись о браке Басс Василия Кондратьевича и Шапошниковой Пелагеи Семёновны.",
                confidence="high",
            )
            db.save_page_analysis(doc_id, fake_pdf.name, page)

            # Checkpointing
            self.assertEqual(db.get_processed_pages(doc_id), {229})

            # Exact phonetic search: "Бас" finds "Басс"
            hits = db.search_people("Бас")
            self.assertEqual(len(hits), 2)

            # Maiden surname search
            hits_maiden = db.search_people("Шапошникова")
            self.assertEqual(len(hits_maiden), 1)
            self.assertEqual(hits_maiden[0]["given_name"], "Пелагея")

            # Full-text search by place
            ft_hits = db.search_fulltext("Одесса")
            self.assertEqual(len(ft_hits), 1)
            self.assertEqual(ft_hits[0]["page_number"], 229)

            # Detail & Stats
            detail = db.get_page_detail(doc_id, 229)
            self.assertIsNotNone(detail)
            self.assertEqual(len(detail["people"]), 2)
            self.assertEqual(db.get_stats()["people"], 2)

            # Exports
            rows = db.export_all_rows()
            csv_p = export_csv(rows, td_path / "out.csv")
            json_p = export_json(rows, td_path / "out.json")
            html_p = export_html(rows, td_path / "out.html")
            self.assertTrue(csv_p.exists() and "Басс" in csv_p.read_text(encoding="utf-8-sig"))
            self.assertEqual(len(json.loads(json_p.read_text(encoding="utf-8"))), 2)
            self.assertTrue("Басс" in html_p.read_text(encoding="utf-8"))
            db.close()

    def test_image_stitching_and_swift_compile(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            imgs = []
            for i in range(5):
                p = td_path / f"scan_{i}.jpg"
                Image.new("RGB", (400, 600), (240, 240, 220)).save(p)
                imgs.append(p)
            batches = stitch_images_to_batches(imgs, td_path / "sheets", cols=2, rows=2)
            self.assertEqual(len(batches), 2)
            self.assertEqual(batches[0].page_numbers, [1, 2, 3, 4])
            self.assertEqual(batches[1].page_numbers, [5])

        if sys.platform == "darwin":
            swift_bin = ensure_swift_renderer()
            self.assertIsNotNone(swift_bin)
            self.assertTrue(swift_bin.exists())

    def test_providers_and_json_extraction(self) -> None:
        # Provider alias resolution
        self.assertEqual(resolve_provider_name("sber"), "gigachat")
        self.assertEqual(resolve_provider_name("alice"), "yandex")
        self.assertEqual(resolve_provider_name("алиса"), "yandex")
        self.assertEqual(resolve_provider_name("openrouter"), "openrouter")

        # JSON fence extraction
        fenced = 'Вот результат:\n```json\n{"pages": []}\n```\nГотово.'
        self.assertEqual(extract_json_block(fenced), '{"pages": []}')

        # OpenAI-compatible payload
        oa = create_analyzer(
            AppConfig(provider="openai", api_key="sk-test", base_url="https://example.com/v1", model="gpt-4o-mini")
        )
        self.assertIsInstance(oa, OpenAICompatibleAnalyzer)
        payload = oa._build_chat_payload("test prompt", "AAAA")
        self.assertEqual(payload["model"], "gpt-4o-mini")
        self.assertEqual(payload["messages"][1]["content"][1]["type"], "image_url")

        # Yandex / Alice model URI formatting
        ya = create_analyzer(
            AppConfig(provider="yandex", api_key="AQVN-test", folder_id="b1g12345", model="qwen3.6-35b-a3b")
        )
        self.assertIsInstance(ya, YandexArchiveAnalyzer)
        self.assertEqual(ya.model, "gpt://b1g12345/qwen3.6-35b-a3b")
        self.assertEqual(ya.auth_scheme, "Api-Key")

        # Sber GigaChat + multipart encoding
        gc = create_analyzer(AppConfig(provider="gigachat", api_key="base64-auth-key"))
        self.assertIsInstance(gc, GigaChatArchiveAnalyzer)
        self.assertEqual(gc.model, "GigaChat-2-Max")
        body, ctype = build_multipart_form_data({"purpose": "general"}, "file", "p1.jpg", b"\xff\xd8\xff")
        self.assertIn("multipart/form-data; boundary=", ctype)
        self.assertIn(b'name="purpose"', body)
        self.assertIn(b'filename="p1.jpg"', body)

        # Ollama works without API key
        ol = create_analyzer(AppConfig(provider="ollama"))
        self.assertIsInstance(ol, OpenAICompatibleAnalyzer)
        self.assertEqual(ol.provider_name, "ollama")

    def test_web_ui_api_roundtrip(self) -> None:
        import threading
        import urllib.request
        from http.server import ThreadingHTTPServer
        from archivision.web_ui import ScanManager, make_handler

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            db_path = td_path / "ui.db"
            fake_pdf = td_path / "sample.pdf"
            fake_pdf.write_bytes(b"%PDF-1.4")

            db = ArchiveDB(db_path)
            doc_id = db.upsert_document(fake_pdf, total_pages=10, mode="full", model="gemini-4-hydrogen")
            db.save_page_analysis(
                doc_id,
                fake_pdf.name,
                PageAnalysis(
                    page_number=1,
                    doc_type="marriage_record",
                    date_text="18.02.1937",
                    year=1937,
                    places=["Одесса"],
                    people=[PersonEntry(surname="Бас", given_name="Алексей")],
                    summary="Брак Бас Алексея.",
                    confidence="high",
                ),
            )
            db.close()

            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(db_path, ScanManager()))
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                # Check HTML page loads
                html_body = urllib.request.urlopen(f"{base}/", timeout=5).read().decode("utf-8")
                self.assertIn("Archivision / Korni", html_body)

                # Check search API
                sr = json.loads(urllib.request.urlopen(f"{base}/api/search?q=%D0%91%D0%B0%D1%81", timeout=5).read().decode("utf-8"))
                self.assertEqual(len(sr["items"]), 1)

                # Edit page via POST /api/page/save
                save_payload = json.dumps({
                    "doc_id": doc_id,
                    "page_number": 1,
                    "doc_type": "marriage_record",
                    "date_text": "18.02.1937",
                    "year": 1937,
                    "act_or_case_number": "207",
                    "archive_ref": "ДАОО Р-8085-9-56",
                    "confidence": "high",
                    "places": ["Одесса", "ул. Средняя 19"],
                    "summary": "Обновлённая запись.",
                    "people": [
                        {"surname": "Бас", "alt_surname": "", "given_name": "Алексей", "patronymic": "Кондратьевич", "role": "жених"}
                    ],
                }).encode("utf-8")
                req = urllib.request.Request(
                    f"{base}/api/page/save",
                    data=save_payload,
                    method="POST",
                    headers={"Content-Type": "application/json"},
                )
                resp = json.loads(urllib.request.urlopen(req, timeout=5).read().decode("utf-8"))
                self.assertTrue(resp["ok"])

                # Verify edit persisted
                detail = json.loads(urllib.request.urlopen(f"{base}/api/page?doc_id={doc_id}&page=1", timeout=5).read().decode("utf-8"))
                self.assertEqual(detail["act_or_case_number"], "207")
                self.assertEqual(detail["people"][0]["patronymic"], "Кондратьевич")
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
