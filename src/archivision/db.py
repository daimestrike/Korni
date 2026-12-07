from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .models import PageAnalysis


def normalize_surname(text: str) -> str:
    """
    Normalize Cyrillic/Latin surname for genealogical search:
    - lowercase, strip punctuation/spaces
    - ё->е, і/ї/й->и, є->е, ъ/ь removed
    - collapse repeated letters (Басс -> бас, Классен -> класен)
    """
    if not text:
        return ""
    s = text.lower().strip()
    repl = str.maketrans({
        "ё": "е",
        "і": "и",
        "ї": "и",
        "є": "е",
        "ґ": "г",
        "ъ": "",
        "ь": "",
    })
    s = s.translate(repl)
    s = re.sub(r"[^a-zа-я0-9]+", "", s)
    s = re.sub(r"(.)\1+", r"\1", s)
    return s


def levenshtein_max1(a: str, b: str) -> bool:
    """Fast check whether Levenshtein edit distance between a and b is <= 1."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        return sum(x != y for x, y in zip(a, b)) <= 1
    if la > lb:
        a, b = b, a
        la, lb = lb, la
    i = j = diffs = 0
    while i < la and j < lb:
        if a[i] != b[j]:
            diffs += 1
            if diffs > 1:
                return False
            j += 1
        else:
            i += 1
            j += 1
    return True


def compute_file_fingerprint(path: Path) -> str:
    """Fast fingerprint using file size + first/last 64KB (instant even on 500MB PDFs)."""
    h = hashlib.sha256()
    if path.is_dir():
        for p in sorted(path.iterdir()):
            if p.is_file():
                h.update(f"{p.name}:{p.stat().st_size};".encode("utf-8"))
        return h.hexdigest()[:16]
    size = path.stat().st_size
    h.update(str(size).encode("utf-8"))
    with path.open("rb") as f:
        h.update(f.read(65536))
        if size > 65536:
            f.seek(max(0, size - 65536))
            h.update(f.read(65536))
    return h.hexdigest()[:16]


class ArchiveDB:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path.expanduser()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA foreign_keys=ON;")
        self._init_schema()

    def close(self) -> None:
        self.conn.close()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                path TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                total_pages INTEGER NOT NULL DEFAULT 0,
                mode TEXT NOT NULL DEFAULT 'full',
                model TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'in_progress',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS pages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                page_number INTEGER NOT NULL,
                doc_type TEXT NOT NULL DEFAULT 'other',
                date_text TEXT NOT NULL DEFAULT '',
                year INTEGER,
                act_or_case_number TEXT NOT NULL DEFAULT '',
                archive_ref TEXT NOT NULL DEFAULT '',
                places_json TEXT NOT NULL DEFAULT '[]',
                summary TEXT NOT NULL DEFAULT '',
                confidence TEXT NOT NULL DEFAULT 'medium',
                raw_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL,
                UNIQUE(doc_id, page_number)
            );

            CREATE TABLE IF NOT EXISTS people (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                page_number INTEGER NOT NULL,
                surname TEXT NOT NULL DEFAULT '',
                alt_surname TEXT NOT NULL DEFAULT '',
                given_name TEXT NOT NULL DEFAULT '',
                patronymic TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL DEFAULT '',
                birth_or_age TEXT NOT NULL DEFAULT '',
                nationality TEXT NOT NULL DEFAULT '',
                origin_or_address TEXT NOT NULL DEFAULT '',
                occupation_or_notes TEXT NOT NULL DEFAULT '',
                surname_norm TEXT NOT NULL DEFAULT '',
                alt_surname_norm TEXT NOT NULL DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_people_surname_norm ON people(surname_norm);
            CREATE INDEX IF NOT EXISTS idx_people_alt_norm ON people(alt_surname_norm);
            CREATE INDEX IF NOT EXISTS idx_people_doc_page ON people(doc_id, page_number);
            CREATE INDEX IF NOT EXISTS idx_pages_year ON pages(year);
            CREATE INDEX IF NOT EXISTS idx_pages_doc_type ON pages(doc_type);

            CREATE VIRTUAL TABLE IF NOT EXISTS archive_fts USING fts5(
                doc_id UNINDEXED,
                page_number UNINDEXED,
                doc_title,
                doc_type,
                date_text,
                act_or_case_number,
                archive_ref,
                places,
                people_text,
                summary,
                tokenize='unicode61'
            );
            """
        )
        self.conn.commit()

    def upsert_document(
        self,
        path: Path,
        total_pages: int,
        mode: str,
        model: str,
        fingerprint: Optional[str] = None,
    ) -> int:
        now = datetime.now(timezone.utc).isoformat()
        fp = fingerprint or compute_file_fingerprint(path)
        p_str = str(path.resolve())
        title = path.name
        cur = self.conn.execute("SELECT id FROM documents WHERE path = ?", (p_str,))
        row = cur.fetchone()
        if row:
            doc_id = int(row["id"])
            self.conn.execute(
                "UPDATE documents SET total_pages=?, mode=?, model=?, fingerprint=?, updated_at=? WHERE id=?",
                (total_pages, mode, model, fp, now, doc_id),
            )
            self.conn.commit()
            return doc_id

        cur = self.conn.execute(
            """
            INSERT INTO documents (path, title, fingerprint, total_pages, mode, model, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 'in_progress', ?, ?)
            """,
            (p_str, title, fp, total_pages, mode, model, now, now),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def mark_document_status(self, doc_id: int, status: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute("UPDATE documents SET status=?, updated_at=? WHERE id=?", (status, now, doc_id))
        self.conn.commit()

    def get_processed_pages(self, doc_id: int) -> Set[int]:
        cur = self.conn.execute("SELECT page_number FROM pages WHERE doc_id = ?", (doc_id,))
        return {int(r["page_number"]) for r in cur.fetchall()}

    def save_page_analysis(self, doc_id: int, doc_title: str, page: PageAnalysis) -> None:
        now = datetime.now(timezone.utc).isoformat()
        places_json = json.dumps(page.places, ensure_ascii=False)
        raw_json = page.model_dump_json()

        self.conn.execute(
            """
            INSERT INTO pages (
                doc_id, page_number, doc_type, date_text, year,
                act_or_case_number, archive_ref, places_json, summary, confidence, raw_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(doc_id, page_number) DO UPDATE SET
                doc_type=excluded.doc_type,
                date_text=excluded.date_text,
                year=excluded.year,
                act_or_case_number=excluded.act_or_case_number,
                archive_ref=excluded.archive_ref,
                places_json=excluded.places_json,
                summary=excluded.summary,
                confidence=excluded.confidence,
                raw_json=excluded.raw_json,
                updated_at=excluded.updated_at
            """,
            (
                doc_id,
                page.page_number,
                page.doc_type,
                page.date_text,
                page.year,
                page.act_or_case_number,
                page.archive_ref,
                places_json,
                page.summary,
                page.confidence,
                raw_json,
                now,
            ),
        )

        # Replace people for this page
        self.conn.execute("DELETE FROM people WHERE doc_id=? AND page_number=?", (doc_id, page.page_number))
        people_tokens: List[str] = []
        for person in page.people:
            s_norm = normalize_surname(person.surname)
            a_norm = normalize_surname(person.alt_surname)
            self.conn.execute(
                """
                INSERT INTO people (
                    doc_id, page_number, surname, alt_surname, given_name, patronymic,
                    role, birth_or_age, nationality, origin_or_address, occupation_or_notes,
                    surname_norm, alt_surname_norm
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    doc_id,
                    page.page_number,
                    person.surname,
                    person.alt_surname,
                    person.given_name,
                    person.patronymic,
                    person.role,
                    person.birth_or_age,
                    person.nationality,
                    person.origin_or_address,
                    person.occupation_or_notes,
                    s_norm,
                    a_norm,
                ),
            )
            parts = [
                person.surname,
                person.alt_surname,
                person.given_name,
                person.patronymic,
                person.role,
                person.nationality,
                person.origin_or_address,
                person.occupation_or_notes,
            ]
            people_tokens.append(" ".join(x for x in parts if x))

        # Refresh FTS index row
        self.conn.execute(
            "DELETE FROM archive_fts WHERE doc_id=? AND page_number=?",
            (str(doc_id), str(page.page_number)),
        )
        self.conn.execute(
            """
            INSERT INTO archive_fts (
                doc_id, page_number, doc_title, doc_type, date_text,
                act_or_case_number, archive_ref, places, people_text, summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(doc_id),
                str(page.page_number),
                doc_title,
                page.doc_type,
                page.date_text,
                page.act_or_case_number,
                page.archive_ref,
                " | ".join(page.places),
                " ; ".join(people_tokens),
                page.summary,
            ),
        )
        self.conn.commit()

    def search_people(
        self,
        query: str,
        fuzzy: bool = False,
        year_from: Optional[int] = None,
        year_to: Optional[int] = None,
        doc_type: Optional[str] = None,
        place: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """
        Search people by surname (exact normalized match, e.g. Бас matches Басс,
        or fuzzy edit-distance <= 1), plus optional full-text/place/year filters.
        """
        q_norm = normalize_surname(query)
        sql = """
            SELECT
                pe.*,
                pa.doc_type, pa.date_text, pa.year, pa.act_or_case_number,
                pa.archive_ref, pa.places_json, pa.summary, pa.confidence,
                d.title AS doc_title, d.path AS doc_path
            FROM people pe
            JOIN pages pa ON pa.doc_id = pe.doc_id AND pa.page_number = pe.page_number
            JOIN documents d ON d.id = pe.doc_id
            WHERE 1=1
        """
        params: List[Any] = []
        if year_from is not None:
            sql += " AND pa.year >= ?"
            params.append(year_from)
        if year_to is not None:
            sql += " AND pa.year <= ?"
            params.append(year_to)
        if doc_type:
            sql += " AND pa.doc_type = ?"
            params.append(doc_type)

        if q_norm and not fuzzy:
            sql += " AND (pe.surname_norm = ? OR pe.alt_surname_norm = ? OR lower(pe.given_name) LIKE ? OR lower(pe.patronymic) LIKE ?)"
            like_q = f"%{query.strip().lower()}%"
            params.extend([q_norm, q_norm, like_q, like_q])

        sql += " ORDER BY pa.year ASC, d.title ASC, pe.page_number ASC"
        rows = [dict(r) for r in self.conn.execute(sql, params).fetchall()]

        if q_norm and fuzzy:
            filtered = []
            q_low = query.strip().lower()
            for r in rows:
                sn = r["surname_norm"]
                an = r["alt_surname_norm"]
                if (
                    (sn and levenshtein_max1(q_norm, sn))
                    or (an and levenshtein_max1(q_norm, an))
                    or q_low in (r["given_name"] or "").lower()
                    or q_low in (r["patronymic"] or "").lower()
                ):
                    filtered.append(r)
            rows = filtered

        if place:
            pl = place.strip().lower()
            rows = [
                r for r in rows
                if pl in (r["origin_or_address"] or "").lower()
                or pl in (r["places_json"] or "").lower()
            ]

        return rows[:limit]

    def search_fulltext(self, query: str, limit: int = 50) -> List[Dict[str, Any]]:
        """Full-text search across all pages (places, summaries, people, archive refs)."""
        clean_q = re.sub(r'["\'*]+', " ", query).strip()
        if not clean_q:
            return []
        fts_query = " ".join(f'"{tok}"*' for tok in clean_q.split())
        sql = """
            SELECT
                CAST(f.doc_id AS INTEGER) AS doc_id,
                CAST(f.page_number AS INTEGER) AS page_number,
                f.doc_title, f.doc_type, f.date_text, f.act_or_case_number,
                f.archive_ref, f.places, f.people_text, f.summary,
                d.path AS doc_path, p.year, p.confidence
            FROM archive_fts f
            JOIN documents d ON d.id = CAST(f.doc_id AS INTEGER)
            JOIN pages p ON p.doc_id = CAST(f.doc_id AS INTEGER) AND p.page_number = CAST(f.page_number AS INTEGER)
            WHERE archive_fts MATCH ?
            ORDER BY rank
            LIMIT ?
        """
        return [dict(r) for r in self.conn.execute(sql, (fts_query, limit)).fetchall()]

    def get_page_detail(self, doc_id: int, page_number: int) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            """
            SELECT pa.*, d.title AS doc_title, d.path AS doc_path
            FROM pages pa
            JOIN documents d ON d.id = pa.doc_id
            WHERE pa.doc_id = ? AND pa.page_number = ?
            """,
            (doc_id, page_number),
        ).fetchone()
        if not row:
            return None
        detail = dict(row)
        detail["places"] = json.loads(detail["places_json"] or "[]")
        people = self.conn.execute(
            "SELECT * FROM people WHERE doc_id=? AND page_number=? ORDER BY id",
            (doc_id, page_number),
        ).fetchall()
        detail["people"] = [dict(p) for p in people]
        return detail

    def list_documents(self) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT
                d.*,
                (SELECT COUNT(*) FROM pages p WHERE p.doc_id = d.id) AS scanned_pages,
                (SELECT COUNT(*) FROM people pe WHERE pe.doc_id = d.id) AS people_count
            FROM documents d
            ORDER BY d.id ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]

    def get_stats(self) -> Dict[str, Any]:
        docs = self.conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        pages = self.conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
        people = self.conn.execute("SELECT COUNT(*) FROM people").fetchone()[0]
        by_type = [
            (r[0], r[1])
            for r in self.conn.execute(
                "SELECT doc_type, COUNT(*) FROM pages GROUP BY doc_type ORDER BY COUNT(*) DESC"
            ).fetchall()
        ]
        by_year = [
            (r[0], r[1])
            for r in self.conn.execute(
                "SELECT year, COUNT(*) FROM pages WHERE year IS NOT NULL GROUP BY year ORDER BY year ASC"
            ).fetchall()
        ]
        return {
            "documents": docs,
            "pages": pages,
            "people": people,
            "by_type": by_type,
            "by_year": by_year,
        }

    def export_all_rows(self) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT
                d.id AS doc_id, d.title AS doc_title, d.path AS doc_path,
                pa.page_number, pa.doc_type, pa.date_text, pa.year,
                pa.act_or_case_number, pa.archive_ref, pa.places_json, pa.summary, pa.confidence,
                pe.surname, pe.alt_surname, pe.given_name, pe.patronymic,
                pe.role, pe.birth_or_age, pe.nationality, pe.origin_or_address, pe.occupation_or_notes
            FROM pages pa
            JOIN documents d ON d.id = pa.doc_id
            LEFT JOIN people pe ON pe.doc_id = pa.doc_id AND pe.page_number = pa.page_number
            ORDER BY d.id ASC, pa.page_number ASC, pe.id ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]
