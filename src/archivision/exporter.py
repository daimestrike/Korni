from __future__ import annotations

import csv
import html
import json
from pathlib import Path
from typing import Any, Dict, List


CSV_COLUMNS = [
    "doc_id",
    "doc_title",
    "page_number",
    "doc_type",
    "year",
    "date_text",
    "act_or_case_number",
    "archive_ref",
    "surname",
    "alt_surname",
    "given_name",
    "patronymic",
    "role",
    "birth_or_age",
    "nationality",
    "origin_or_address",
    "places",
    "occupation_or_notes",
    "summary",
    "confidence",
    "doc_path",
]


def _normalize_row(r: Dict[str, Any]) -> Dict[str, Any]:
    places_raw = r.get("places_json") or "[]"
    try:
        places_list = json.loads(places_raw) if isinstance(places_raw, str) else list(places_raw)
    except Exception:
        places_list = []
    out = dict(r)
    out["places"] = "; ".join(str(x) for x in places_list if x)
    return out


def export_csv(rows: List[Dict[str, Any]], out_path: Path) -> Path:
    out_path = out_path.expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow(_normalize_row(r))
    return out_path


def export_json(rows: List[Dict[str, Any]], out_path: Path) -> Path:
    out_path = out_path.expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    normalized = [_normalize_row(r) for r in rows]
    out_path.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_path


def export_html(rows: List[Dict[str, Any]], out_path: Path, title: str = "Archivision — Архивный индекс") -> Path:
    out_path = out_path.expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    trs: List[str] = []
    for r in rows:
        nr = _normalize_row(r)
        fio = " ".join(
            x for x in [nr.get("surname"), nr.get("given_name"), nr.get("patronymic")] if x
        )
        if nr.get("alt_surname"):
            fio += f" ({nr['alt_surname']})"
        who = html.escape(fio or "—")
        role = html.escape(str(nr.get("role") or ""))
        what = html.escape(
            " · ".join(
                x for x in [nr.get("doc_type"), nr.get("date_text") or str(nr.get("year") or ""), nr.get("act_or_case_number")]
                if x
            )
        )
        where = html.escape(
            " | ".join(x for x in [nr.get("origin_or_address"), nr.get("places")] if x) or "—"
        )
        summary = html.escape(str(nr.get("summary") or ""))
        doc_label = html.escape(f"{nr.get('doc_title', '')} · стр. {nr.get('page_number', '')}")
        trs.append(
            f"<tr><td>{doc_label}</td><td><b>{who}</b><br><small>{role}</small></td>"
            f"<td>{what}</td><td>{where}</td><td>{summary}</td></tr>"
        )

    doc_html = f"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 24px; background: #f8f9fb; color: #1c2430; }}
  h1 {{ font-size: 20px; margin-bottom: 12px; }}
  input {{ width: 100%; max-width: 460px; padding: 10px 12px; font-size: 14px; border: 1px solid #cbd5e1; border-radius: 8px; margin-bottom: 16px; }}
  table {{ width: 100%; border-collapse: collapse; background: #fff; border-radius: 8px; overflow: hidden; box-shadow: 0 1px 3px rgba(0,0,0,.08); }}
  th, td {{ text-align: left; padding: 10px 12px; border-bottom: 1px solid #e2e8f0; vertical-align: top; font-size: 13px; }}
  th {{ background: #1e293b; color: #fff; position: sticky; top: 0; }}
  tr:hover {{ background: #f1f5f9; }}
  small {{ color: #64748b; }}
</style>
</head>
<body>
<h1>{html.escape(title)} ({len(rows)} записей)</h1>
<input id="q" type="search" placeholder="Фильтр по фамилии, месту, году, документу..." oninput="filterRows()">
<table id="tbl">
<thead><tr><th>Документ / стр.</th><th>Кто</th><th>Что / Дата</th><th>Откуда</th><th>Суть</th></tr></thead>
<tbody>
{"".join(trs)}
</tbody>
</table>
<script>
function filterRows() {{
  const q = document.getElementById('q').value.toLowerCase().trim();
  const rows = document.querySelectorAll('#tbl tbody tr');
  for (const tr of rows) {{
    tr.style.display = !q || tr.innerText.toLowerCase().includes(q) ? '' : 'none';
  }}
}}
</script>
</body>
</html>
"""
    out_path.write_text(doc_html, encoding="utf-8")
    return out_path
