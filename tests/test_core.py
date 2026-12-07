from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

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


if __name__ == "__main__":
    unittest.main()
