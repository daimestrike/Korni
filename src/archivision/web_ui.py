from __future__ import annotations

import concurrent.futures
import json
import shutil
import tempfile
import threading
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __version__
from .analyzer import create_analyzer
from .config import AppConfig, DEFAULT_HOME, PROVIDER_DEFAULTS, resolve_provider_name
from .db import ArchiveDB
from .exporter import export_csv, export_html, export_json
from .models import PageAnalysis, PersonEntry
from .pdf_renderer import (
    IMAGE_EXTENSIONS,
    discover_inputs,
    get_pdf_info,
    render_pdf_batches,
    stitch_images_to_batches,
)

CACHE_DIR = DEFAULT_HOME / "page_cache"
UPLOAD_DIR = DEFAULT_HOME / "uploads"


class ScanManager:
    """Background scan job controller for the local Web UI."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.state: Dict[str, Any] = {
            "running": False,
            "current_doc": "",
            "done_batches": 0,
            "total_batches": 0,
            "pages_saved": 0,
            "people_saved": 0,
            "error": "",
            "message": "Готов к запуску",
        }

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self.state)

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            if self.state["running"]:
                self.state["message"] = "Останавливаю после текущей пачки..."

    def start(self, target_path: Path, mode: str, cfg: AppConfig) -> None:
        with self._lock:
            if self.state["running"]:
                raise RuntimeError("Сканирование уже идёт.")
            self._stop_event.clear()
            self.state.update(
                {
                    "running": True,
                    "current_doc": target_path.name,
                    "done_batches": 0,
                    "total_batches": 0,
                    "pages_saved": 0,
                    "people_saved": 0,
                    "error": "",
                    "message": f"Подготовка {target_path.name}...",
                }
            )
        self._thread = threading.Thread(
            target=self._run, args=(target_path, mode, cfg), daemon=True
        )
        self._thread.start()

    def _run(self, target_path: Path, mode: str, cfg: AppConfig) -> None:
        db = ArchiveDB(cfg.db_path)
        try:
            inputs = discover_inputs(target_path)
            if not inputs:
                raise RuntimeError(f"Не найдено PDF или изображений в: {target_path}")
            analyzer = create_analyzer(cfg)
            cols, rows = (3, 5) if mode == "zags" else ((1, 1) if mode == "single" else (2, 2))
            render_mode = "zags" if mode == "zags" else "full"

            for kind, doc_path, files in inputs:
                if self._stop_event.is_set():
                    break
                page_count = get_pdf_info(doc_path)[0] if kind == "pdf" else len(files)
                doc_id = db.upsert_document(doc_path, total_pages=page_count, mode=mode, model=analyzer.model)
                done_pages = db.get_processed_pages(doc_id)

                with self._lock:
                    self.state["current_doc"] = doc_path.name
                    self.state["message"] = f"Рендеринг {doc_path.name} ({page_count} стр.)..."

                tmp_dir = Path(tempfile.mkdtemp(prefix="archivision_ui_"))
                try:
                    if kind == "pdf":
                        all_batches = render_pdf_batches(doc_path, tmp_dir, mode=render_mode, cols=cols, rows=rows)
                    else:
                        all_batches = stitch_images_to_batches(files, tmp_dir, cols=cols, rows=rows)

                    pending = [b for b in all_batches if any(p not in done_pages for p in b.page_numbers)]
                    with self._lock:
                        self.state["done_batches"] = 0
                        self.state["total_batches"] = len(pending)
                        self.state["message"] = f"Распознаю {doc_path.name} ({len(pending)} пачек)..."

                    def _proc(batch):
                        if self._stop_event.is_set():
                            return batch, []
                        return batch, analyzer.analyze_batch(
                            batch.image_path, batch.page_numbers, doc_title=doc_path.name, mode=render_mode
                        )

                    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, cfg.workers)) as pool:
                        futs = [pool.submit(_proc, b) for b in pending]
                        for fut in concurrent.futures.as_completed(futs):
                            batch, pages = fut.result()
                            for po in pages:
                                db.save_page_analysis(doc_id, doc_path.name, po)
                                with self._lock:
                                    self.state["pages_saved"] += 1
                                    self.state["people_saved"] += len(po.people)
                            with self._lock:
                                self.state["done_batches"] += 1

                    if len(db.get_processed_pages(doc_id)) >= page_count:
                        db.mark_document_status(doc_id, "done")
                finally:
                    shutil.rmtree(tmp_dir, ignore_errors=True)

            with self._lock:
                self.state["message"] = "Остановлено (прогресс сохранён)" if self._stop_event.is_set() else "Сканирование завершено!"
        except Exception as exc:
            with self._lock:
                self.state["error"] = str(exc)
                self.state["message"] = f"Ошибка: {exc}"
        finally:
            db.close()
            with self._lock:
                self.state["running"] = False


def render_single_page_image(doc_path: Path, page_number: int) -> Optional[Path]:
    """Render and cache a single page as JPEG for the left pane viewer."""
    if not doc_path.exists():
        return None
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_key = f"{abs(hash(str(doc_path)))}_{page_number}.jpg"
    out_file = CACHE_DIR / cache_key
    if out_file.exists() and out_file.stat().st_size > 1000:
        return out_file

    if doc_path.is_file() and doc_path.suffix.lower() == ".pdf":
        tmp_dir = Path(tempfile.mkdtemp(prefix="av_page_"))
        try:
            batches = render_pdf_batches(
                doc_path, tmp_dir, mode="full", cols=1, rows=1, start_page=page_number, end_page=page_number
            )
            if batches and batches[0].image_path.exists():
                shutil.copyfile(batches[0].image_path, out_file)
                return out_file
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        return None

    if doc_path.is_file() and doc_path.suffix.lower() in IMAGE_EXTENSIONS:
        shutil.copyfile(doc_path, out_file)
        return out_file

    if doc_path.is_dir():
        imgs = sorted(f for f in doc_path.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_EXTENSIONS)
        if 1 <= page_number <= len(imgs):
            shutil.copyfile(imgs[page_number - 1], out_file)
            return out_file
    return None


HTML_PAGE = r"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Archivision / Korni — Локальный архив</title>
<style>
  :root {
    --bg: #0f141c; --panel: #161d29; --panel2: #1d2636; --border: #2a364b;
    --text: #e6edf7; --muted: #8ea0b8; --accent: #38bdf8; --green: #4ade80; --danger: #f87171; --warn: #facc15;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); height: 100vh; display: flex; flex-direction: column; overflow: hidden; }
  header { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; padding: 10px 16px; background: var(--panel); border-bottom: 1px solid var(--border); }
  .brand { font-weight: 700; color: var(--accent); font-size: 16px; margin-right: 8px; }
  input, select, textarea, button { font: inherit; color: var(--text); background: var(--panel2); border: 1px solid var(--border); border-radius: 7px; padding: 6px 10px; }
  input:focus, select:focus, textarea:focus { outline: none; border-color: var(--accent); }
  button { cursor: pointer; font-weight: 500; transition: .15s; }
  button:hover { border-color: var(--accent); }
  button.primary { background: #0284c7; border-color: #0284c7; color: #fff; }
  button.primary:hover { background: #0369a1; }
  button.success { background: #15803d; border-color: #15803d; color: #fff; }
  button.danger { background: #991b1b; border-color: #991b1b; color: #fff; }
  .spacer { flex: 1; }
  .status-bar { display: flex; align-items: center; gap: 12px; padding: 6px 16px; background: #121822; border-bottom: 1px solid var(--border); font-size: 13px; color: var(--muted); }
  .status-bar .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--green); }
  .status-bar .dot.busy { background: var(--warn); animation: pulse 1s infinite; }
  @keyframes pulse { 50% { opacity: .3; } }

  main { flex: 1; display: grid; grid-template-columns: 270px 1fr 1.15fr; min-height: 0; }
  .sidebar { border-right: 1px solid var(--border); background: var(--panel); display: flex; flex-direction: column; min-height: 0; }
  .sidebar-head { padding: 10px; border-bottom: 1px solid var(--border); display: flex; flex-direction: column; gap: 6px; }
  .list { flex: 1; overflow-y: auto; }
  .item { padding: 9px 12px; border-bottom: 1px solid #1f293b; cursor: pointer; font-size: 13px; }
  .item:hover { background: var(--panel2); }
  .item.active { background: #1e3a5f; border-left: 3px solid var(--accent); }
  .item .title { font-weight: 600; color: #fff; }
  .item .sub { color: var(--muted); font-size: 12px; margin-top: 2px; }

  .viewer { border-right: 1px solid var(--border); display: flex; flex-direction: column; min-height: 0; background: #0b0f15; }
  .viewer-bar { padding: 8px 12px; background: var(--panel); border-bottom: 1px solid var(--border); display: flex; align-items: center; gap: 8px; font-size: 13px; }
  .viewer-canvas { flex: 1; overflow: auto; display: flex; align-items: flex-start; justify-content: center; padding: 14px; }
  .viewer-canvas img { max-width: 100%; border-radius: 6px; box-shadow: 0 4px 20px rgba(0,0,0,.5); transform-origin: top center; transition: transform .1s; }
  .empty-state { color: var(--muted); text-align: center; margin: auto; padding: 30px; font-size: 14px; line-height: 1.6; }

  .editor { display: flex; flex-direction: column; min-height: 0; background: var(--bg); }
  .editor-scroll { flex: 1; overflow-y: auto; padding: 14px 16px; }
  .grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 10px; }
  label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
  table { width: 100%; border-collapse: collapse; margin-top: 8px; font-size: 12px; }
  th, td { border: 1px solid var(--border); padding: 4px; text-align: left; }
  th { background: var(--panel2); color: var(--muted); font-weight: 600; }
  td input { width: 100%; border: none; background: transparent; padding: 4px; font-size: 12px; border-radius: 3px; }
  td input:focus { background: var(--panel2); }
  .editor-foot { padding: 10px 16px; border-top: 1px solid var(--border); background: var(--panel); display: flex; gap: 10px; align-items: center; }

  dialog { background: var(--panel); color: var(--text); border: 1px solid var(--border); border-radius: 12px; padding: 18px 20px; max-width: 560px; width: 92%; }
  dialog::backdrop { background: rgba(0,0,0,.65); }
  .modal-row { display: flex; flex-direction: column; gap: 10px; margin: 12px 0; }
  .modal-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 14px; }
  .pill { display: inline-block; padding: 2px 8px; border-radius: 99px; font-size: 11px; background: var(--panel2); color: var(--accent); }
</style>
</head>
<body>
<header>
  <span class="brand">Archivision / Korni</span>
  <button class="primary" onclick="openScanModal()">▶ Сканировать PDF / папку</button>
  <button id="btnStop" class="danger" style="display:none" onclick="stopScan()">■ Стоп</button>
  <button onclick="openSettingsModal()">⚙ Настройки ИИ</button>
  <span class="spacer"></span>
  <a href="/api/export?format=html" target="_blank"><button>HTML</button></a>
  <a href="/api/export?format=csv"><button>CSV (Excel)</button></a>
  <a href="/api/export?format=json"><button>JSON</button></a>
</header>

<div class="status-bar">
  <span id="statusDot" class="dot"></span>
  <span id="statusText">Загрузка...</span>
  <span class="spacer"></span>
  <span id="statsSummary"></span>
</div>

<main>
  <aside class="sidebar">
    <div class="sidebar-head">
      <div style="display:flex;gap:6px;">
        <input id="qInput" type="search" placeholder="Поиск: Бас, Одесса..." style="flex:1" onkeydown="if(event.key==='Enter')runSearch()">
        <button class="primary" onclick="runSearch()">Найти</button>
      </div>
      <div style="display:flex;gap:10px;font-size:12px;color:var(--muted);align-items:center;">
        <label style="flex-direction:row;align-items:center;gap:4px;"><input id="qFuzzy" type="checkbox"> Нечёткий</label>
        <label style="flex-direction:row;align-items:center;gap:4px;"><input id="qFull" type="checkbox"> Весь текст</label>
        <button style="margin-left:auto;padding:2px 8px;font-size:11px;" onclick="loadAllPages()">Все стр.</button>
      </div>
    </div>
    <div id="listBox" class="list"></div>
  </aside>

  <section class="viewer">
    <div class="viewer-bar">
      <span id="viewerTitle" style="font-weight:600;">Скан страницы</span>
      <span class="spacer"></span>
      <button onclick="zoomBy(-0.2)">−</button>
      <button onclick="setZoom(1)">100%</button>
      <button onclick="zoomBy(0.2)">+</button>
    </div>
    <div id="viewerCanvas" class="viewer-canvas">
      <div class="empty-state">Выберите запись слева, чтобы увидеть скан страницы и отредактировать данные.<br><br>Или нажмите <b>«▶ Сканировать PDF / папку»</b> сверху.</div>
    </div>
  </section>

  <section class="editor">
    <div id="editorScroll" class="editor-scroll">
      <div class="empty-state">Здесь появится карточка страницы (Кто / Что / Откуда) с редактируемой таблицей людей.</div>
    </div>
    <div id="editorFoot" class="editor-foot" style="display:none">
      <button onclick="addPersonRow()">+ Добавить человека</button>
      <span class="spacer"></span>
      <span id="saveMsg" style="font-size:12px;color:var(--green);"></span>
      <button class="success" onclick="saveCurrentPage()">💾 Сохранить в базу</button>
    </div>
  </section>
</main>

<!-- Scan Modal -->
<dialog id="scanModal">
  <h3 style="margin:0 0 8px">Запуск сканирования</h3>
  <div class="modal-row">
    <label>Загрузить PDF или скан прямо с диска:
      <input id="scanFile" type="file" accept=".pdf,.jpg,.jpeg,.png,.tif,.tiff,.webp">
    </label>
    <div style="text-align:center;color:var(--muted);font-size:12px;">— ИЛИ укажите локальный путь к файлу / папке —</div>
    <label>Путь на компьютере:
      <input id="scanPath" type="text" placeholder="/Users/.../Desktop/док/f_P-4033_5_969.pdf">
    </label>
    <label>Режим распознавания:
      <select id="scanMode">
        <option value="auto">Универсальный (2×2 полные страницы — дела, справки, метрики)</option>
        <option value="zags">Книги ЗАГС (3×5 вырезки шапок с фамилиями — быстро и дёшево)</option>
        <option value="single">По 1 странице (максимальная чёткость сложного почерка)</option>
      </select>
    </label>
  </div>
  <div class="modal-actions">
    <button onclick="document.getElementById('scanModal').close()">Отмена</button>
    <button class="primary" onclick="startScan()">▶ Запустить</button>
  </div>
</dialog>

<!-- Settings Modal -->
<dialog id="settingsModal">
  <h3 style="margin:0 0 8px">Настройки ИИ (API)</h3>
  <div class="modal-row">
    <label>Провайдер:
      <select id="cfgProvider" onchange="onProviderChange()">
        <option value="gemini">Google Gemini (gemini-4-hydrogen)</option>
        <option value="openai">OpenAI / OpenAI-совместимый API</option>
        <option value="openrouter">OpenRouter</option>
        <option value="gigachat">Сбер GigaChat (GigaChat-2-Max)</option>
        <option value="yandex">Яндекс AI Studio / Алиса</option>
        <option value="ollama">Локальный Ollama (без ключа)</option>
      </select>
    </label>
    <label>API-ключ (или Authorization Key для GigaChat):
      <input id="cfgKey" type="password" placeholder="Оставьте пустым, чтобы не менять текущий ключ">
    </label>
    <label>Модель (оставьте пустой для значения по умолчанию):
      <input id="cfgModel" type="text" placeholder="gemini-4-hydrogen / gpt-4o-mini / GigaChat-2-Max / qwen3.6-35b-a3b">
    </label>
    <label>Base URL (для OpenAI-совместимых прокси / серверов):
      <input id="cfgBaseUrl" type="text" placeholder="По умолчанию для выбранного провайдера">
    </label>
    <label>Yandex Folder ID (только для Яндекс / Алисы):
      <input id="cfgFolderId" type="text" placeholder="b1gXXXXXXXXXXXX">
    </label>
    <label>Параллельных потоков:
      <input id="cfgWorkers" type="number" min="1" max="10" value="3">
    </label>
  </div>
  <div class="modal-actions">
    <button onclick="document.getElementById('settingsModal').close()">Отмена</button>
    <button class="success" onclick="saveSettings()">💾 Сохранить</button>
  </div>
</dialog>

<script>
let currentDocId = null;
let currentPageNum = null;
let currentPageData = null;
let zoom = 1.0;

async function api(url, opts={}) {
  const res = await fetch(url, opts);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
  return data;
}

function setZoom(z) {
  zoom = Math.max(0.4, Math.min(3.5, z));
  const img = document.getElementById('pageImg');
  if (img) img.style.transform = `scale(${zoom})`;
}
function zoomBy(d) { setZoom(zoom + d); }

async function refreshStatus() {
  try {
    const [st, stats] = await Promise.all([api('/api/scan/status'), api('/api/stats')]);
    document.getElementById('statusText').textContent = st.running
      ? `${st.message} (${st.done_batches}/${st.total_batches} пачек, стр: ${st.pages_saved}, людей: ${st.people_saved})`
      : (st.error ? `Ошибка: ${st.error}` : st.message);
    document.getElementById('statusDot').className = st.running ? 'dot busy' : 'dot';
    document.getElementById('btnStop').style.display = st.running ? '' : 'none';
    document.getElementById('statsSummary').textContent =
      `Дел: ${stats.documents} · Страниц: ${stats.pages} · Людей: ${stats.people}`;
  } catch (e) {}
}

async function loadAllPages() {
  document.getElementById('qInput').value = '';
  const data = await api('/api/pages');
  renderList(data.items || []);
}

async function runSearch() {
  const q = document.getElementById('qInput').value.trim();
  if (!q) return loadAllPages();
  const fuzzy = document.getElementById('qFuzzy').checked ? '1' : '0';
  const full = document.getElementById('qFull').checked ? '1' : '0';
  const data = await api(`/api/search?q=${encodeURIComponent(q)}&fuzzy=${fuzzy}&fulltext=${full}`);
  renderList(data.items || []);
}

function renderList(items) {
  const box = document.getElementById('listBox');
  if (!items.length) {
    box.innerHTML = '<div class="empty-state">Записей пока нет.</div>';
    return;
  }
  box.innerHTML = items.map(it => {
    const active = (it.doc_id === currentDocId && it.page_number === currentPageNum) ? ' active' : '';
    const sub = [it.date_text || it.year || '', it.subtitle || it.summary || ''].filter(Boolean).join(' · ');
    return `<div class="item${active}" onclick="openPage(${it.doc_id}, ${it.page_number})">
      <div class="title">${esc(it.title || it.doc_title)} <span class="pill">стр. ${it.page_number}</span></div>
      <div class="sub">${esc(sub).slice(0, 95)}</div>
    </div>`;
  }).join('');
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

async function openPage(docId, pageNum) {
  currentDocId = docId;
  currentPageNum = pageNum;
  zoom = 1.0;
  document.getElementById('saveMsg').textContent = '';

  const detail = await api(`/api/page?doc_id=${docId}&page=${pageNum}`);
  currentPageData = detail;

  document.getElementById('viewerTitle').textContent = `${detail.doc_title} · стр. ${detail.page_number}`;
  document.getElementById('viewerCanvas').innerHTML =
    `<img id="pageImg" src="/api/page_image?doc_id=${docId}&page=${pageNum}&t=${Date.now()}" alt="Страница ${pageNum}" onerror="this.outerHTML='<div class=empty-state>Исходный файл не найден на диске:<br>${esc(detail.doc_path)}</div>'">`;

  renderEditor(detail);
  document.getElementById('editorFoot').style.display = 'flex';
}

function renderEditor(d) {
  const placesStr = (d.places || []).join(', ');
  const rowsHtml = (d.people || []).map((p, idx) => personRowHtml(p, idx)).join('');
  document.getElementById('editorScroll').innerHTML = `
    <div class="grid2">
      <label>Тип документа
        <input id="fDocType" value="${esc(d.doc_type)}">
      </label>
      <label>Дата (текст)
        <input id="fDate" value="${esc(d.date_text)}">
      </label>
      <label>Год (число)
        <input id="fYear" type="number" value="${d.year ?? ''}">
      </label>
      <label>№ акта / дела
        <input id="fAct" value="${esc(d.act_or_case_number)}">
      </label>
      <label>Архивный шифр
        <input id="fRef" value="${esc(d.archive_ref)}">
      </label>
      <label>Уверенность
        <select id="fConf">
          <option value="high" ${d.confidence==='high'?'selected':''}>high</option>
          <option value="medium" ${d.confidence==='medium'?'selected':''}>medium</option>
          <option value="low" ${d.confidence==='low'?'selected':''}>low</option>
        </select>
      </label>
    </div>
    <label style="margin-bottom:10px">Откуда (места через запятую)
      <input id="fPlaces" value="${esc(placesStr)}">
    </label>
    <label style="margin-bottom:12px">Краткая суть (Что)
      <textarea id="fSummary" rows="2">${esc(d.summary)}</textarea>
    </label>
    <div style="font-weight:600;font-size:13px;margin-bottom:4px;">Люди на странице (кликните по ячейке для правки):</div>
    <table>
      <thead>
        <tr>
          <th>Фамилия</th><th>До брака / вар.</th><th>Имя</th><th>Отчество</th>
          <th>Роль</th><th>Возраст/г.р.</th><th>Откуда</th><th>Примечания</th><th></th>
        </tr>
      </thead>
      <tbody id="peopleTbody">${rowsHtml}</tbody>
    </table>
  `;
}

function personRowHtml(p) {
  return `<tr>
    <td><input data-k="surname" value="${esc(p.surname)}"></td>
    <td><input data-k="alt_surname" value="${esc(p.alt_surname)}"></td>
    <td><input data-k="given_name" value="${esc(p.given_name)}"></td>
    <td><input data-k="patronymic" value="${esc(p.patronymic)}"></td>
    <td><input data-k="role" value="${esc(p.role)}"></td>
    <td><input data-k="birth_or_age" value="${esc(p.birth_or_age)}"></td>
    <td><input data-k="origin_or_address" value="${esc(p.origin_or_address)}"></td>
    <td><input data-k="occupation_or_notes" value="${esc(p.occupation_or_notes)}"></td>
    <td style="text-align:center"><button style="padding:2px 6px" onclick="this.closest('tr').remove()">✕</button></td>
  </tr>`;
}

function addPersonRow() {
  const tb = document.getElementById('peopleTbody');
  if (tb) tb.insertAdjacentHTML('beforeend', personRowHtml({}));
}

async function saveCurrentPage() {
  if (!currentDocId) return;
  const people = [];
  for (const tr of document.querySelectorAll('#peopleTbody tr')) {
    const obj = { nationality: '' };
    for (const inp of tr.querySelectorAll('input[data-k]')) {
      obj[inp.dataset.k] = inp.value.trim();
    }
    if (obj.surname || obj.given_name || obj.alt_surname) people.push(obj);
  }
  const yearVal = document.getElementById('fYear').value.trim();
  const payload = {
    doc_id: currentDocId,
    page_number: currentPageNum,
    doc_type: document.getElementById('fDocType').value.trim() || 'other',
    date_text: document.getElementById('fDate').value.trim(),
    year: yearVal ? parseInt(yearVal, 10) : null,
    act_or_case_number: document.getElementById('fAct').value.trim(),
    archive_ref: document.getElementById('fRef').value.trim(),
    confidence: document.getElementById('fConf').value,
    places: document.getElementById('fPlaces').value.split(',').map(s => s.trim()).filter(Boolean),
    summary: document.getElementById('fSummary').value.trim(),
    people,
  };
  await api('/api/page/save', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload),
  });
  document.getElementById('saveMsg').textContent = '✔ Сохранено';
  refreshStatus();
}

function openScanModal() { document.getElementById('scanModal').showModal(); }

async function startScan() {
  const fileInput = document.getElementById('scanFile');
  let targetPath = document.getElementById('scanPath').value.trim();
  const mode = document.getElementById('scanMode').value;

  try {
    if (fileInput.files && fileInput.files.length > 0) {
      const f = fileInput.files[0];
      const buf = await f.arrayBuffer();
      const up = await api(`/api/upload?filename=${encodeURIComponent(f.name)}`, {
        method: 'POST',
        headers: {'Content-Type': 'application/octet-stream'},
        body: buf,
      });
      targetPath = up.path;
    }
    if (!targetPath) return alert('Выберите файл или укажите путь к PDF/папке.');
    await api('/api/scan/start', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ path: targetPath, mode }),
    });
    document.getElementById('scanModal').close();
    refreshStatus();
  } catch (e) {
    alert(e.message);
  }
}

async function stopScan() {
  await api('/api/scan/stop', { method: 'POST' });
  refreshStatus();
}

async function openSettingsModal() {
  const cfg = await api('/api/config');
  document.getElementById('cfgProvider').value = cfg.provider || 'gemini';
  document.getElementById('cfgKey').value = '';
  document.getElementById('cfgModel').value = cfg.model || '';
  document.getElementById('cfgBaseUrl').value = cfg.base_url || '';
  document.getElementById('cfgFolderId').value = cfg.folder_id || '';
  document.getElementById('cfgWorkers').value = cfg.workers || 3;
  document.getElementById('settingsModal').showModal();
}

function onProviderChange() {
  document.getElementById('cfgModel').value = '';
  document.getElementById('cfgBaseUrl').value = '';
}

async function saveSettings() {
  const payload = {
    provider: document.getElementById('cfgProvider').value,
    api_key: document.getElementById('cfgKey').value.trim() || null,
    model: document.getElementById('cfgModel').value.trim() || null,
    base_url: document.getElementById('cfgBaseUrl').value.trim() || null,
    folder_id: document.getElementById('cfgFolderId').value.trim() || null,
    workers: parseInt(document.getElementById('cfgWorkers').value, 10) || 3,
  };
  await api('/api/config', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload),
  });
  document.getElementById('settingsModal').close();
  refreshStatus();
}

loadAllPages();
refreshStatus();
setInterval(refreshStatus, 2500);
</script>
</body>
</html>
"""


def make_handler(db_path: Path, scan_mgr: ScanManager):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return  # keep terminal clean

        def _send_json(self, obj: Any, status: int = 200) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json_body(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)

            if parsed.path == "/":
                raw = HTML_PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if parsed.path == "/api/scan/status":
                self._send_json(scan_mgr.snapshot())
                return

            if parsed.path == "/api/config":
                cfg = AppConfig.load()
                self._send_json(
                    {
                        "provider": cfg.provider,
                        "model": cfg.model or "",
                        "effective_model": cfg.effective_model(),
                        "base_url": cfg.base_url or "",
                        "folder_id": cfg.folder_id or "",
                        "workers": cfg.workers,
                        "api_key_set": bool(cfg.effective_api_key()),
                        "providers": list(PROVIDER_DEFAULTS.keys()),
                    }
                )
                return

            db = ArchiveDB(db_path)
            try:
                if parsed.path == "/api/stats":
                    self._send_json(db.get_stats())
                    return

                if parsed.path == "/api/pages":
                    rows = db.conn.execute(
                        """
                        SELECT pa.doc_id, pa.page_number, pa.date_text, pa.year, pa.summary,
                               d.title AS doc_title
                        FROM pages pa JOIN documents d ON d.id = pa.doc_id
                        ORDER BY pa.doc_id DESC, pa.page_number ASC
                        LIMIT 300
                        """
                    ).fetchall()
                    self._send_json({"items": [dict(r) for r in rows]})
                    return

                if parsed.path == "/api/search":
                    q = (qs.get("q") or [""])[0]
                    fuzzy = (qs.get("fuzzy") or ["0"])[0] == "1"
                    fulltext = (qs.get("fulltext") or ["0"])[0] == "1"
                    if fulltext:
                        hits = db.search_fulltext(q, limit=200)
                        items = [
                            {
                                "doc_id": h["doc_id"],
                                "page_number": h["page_number"],
                                "title": h["doc_title"],
                                "date_text": h["date_text"],
                                "year": h["year"],
                                "subtitle": h["places"] or h["summary"],
                            }
                            for h in hits
                        ]
                    else:
                        hits = db.search_people(q, fuzzy=fuzzy, limit=200)
                        items = [
                            {
                                "doc_id": h["doc_id"],
                                "page_number": h["page_number"],
                                "title": " ".join(x for x in [h["surname"], h["given_name"], h["patronymic"]] if x),
                                "date_text": h["date_text"],
                                "year": h["year"],
                                "subtitle": f"{h['doc_title']} · {h['origin_or_address'] or h['role']}",
                            }
                            for h in hits
                        ]
                    self._send_json({"items": items})
                    return

                if parsed.path == "/api/page":
                    doc_id = int((qs.get("doc_id") or ["0"])[0])
                    page = int((qs.get("page") or ["0"])[0])
                    detail = db.get_page_detail(doc_id, page)
                    if not detail:
                        self._send_json({"error": "Страница не найдена"}, status=404)
                        return
                    self._send_json(detail)
                    return

                if parsed.path == "/api/page_image":
                    doc_id = int((qs.get("doc_id") or ["0"])[0])
                    page = int((qs.get("page") or ["0"])[0])
                    detail = db.get_page_detail(doc_id, page)
                    if not detail:
                        self.send_error(404)
                        return
                    img_path = render_single_page_image(Path(detail["doc_path"]), page)
                    if not img_path or not img_path.exists():
                        self.send_error(404)
                        return
                    raw = img_path.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return

                if parsed.path == "/api/export":
                    fmt = (qs.get("format") or ["html"])[0].lower()
                    rows = db.export_all_rows()
                    tmp_dir = Path(tempfile.mkdtemp(prefix="av_exp_"))
                    try:
                        if fmt == "csv":
                            p = export_csv(rows, tmp_dir / "archivision.csv")
                            ctype, fname = "text/csv; charset=utf-8", "archivision.csv"
                        elif fmt == "json":
                            p = export_json(rows, tmp_dir / "archivision.json")
                            ctype, fname = "application/json; charset=utf-8", "archivision.json"
                        else:
                            p = export_html(rows, tmp_dir / "archivision.html")
                            ctype, fname = "text/html; charset=utf-8", "archivision.html"
                        raw = p.read_bytes()
                        self.send_response(200)
                        self.send_header("Content-Type", ctype)
                        if fmt != "html":
                            self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                        self.send_header("Content-Length", str(len(raw)))
                        self.end_headers()
                        self.wfile.write(raw)
                    finally:
                        shutil.rmtree(tmp_dir, ignore_errors=True)
                    return

                self.send_error(HTTPStatus.NOT_FOUND)
            finally:
                db.close()

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                if parsed.path == "/api/upload":
                    fname = Path((qs.get("filename") or ["upload.pdf"])[0]).name
                    length = int(self.headers.get("Content-Length", "0"))
                    data = self.rfile.read(length)
                    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
                    dest = UPLOAD_DIR / fname
                    dest.write_bytes(data)
                    self._send_json({"path": str(dest)})
                    return

                if parsed.path == "/api/config":
                    body = self._read_json_body()
                    cfg = AppConfig.load()
                    if body.get("provider"):
                        cfg.provider = resolve_provider_name(body["provider"])
                    if body.get("api_key"):
                        cfg.api_key = body["api_key"]
                    cfg.model = body.get("model") or None
                    cfg.base_url = body.get("base_url") or None
                    cfg.folder_id = body.get("folder_id") or None
                    if body.get("workers"):
                        cfg.workers = max(1, int(body["workers"]))
                    cfg.save()
                    self._send_json({"ok": True})
                    return

                if parsed.path == "/api/scan/start":
                    body = self._read_json_body()
                    target = Path(body.get("path", "")).expanduser()
                    mode = body.get("mode", "auto")
                    cfg = AppConfig.load()
                    cfg.db_path = db_path
                    scan_mgr.start(target, mode, cfg)
                    self._send_json({"ok": True})
                    return

                if parsed.path == "/api/scan/stop":
                    scan_mgr.stop()
                    self._send_json({"ok": True})
                    return

                if parsed.path == "/api/page/save":
                    body = self._read_json_body()
                    doc_id = int(body["doc_id"])
                    page_num = int(body["page_number"])
                    db = ArchiveDB(db_path)
                    try:
                        doc_row = db.conn.execute("SELECT title FROM documents WHERE id=?", (doc_id,)).fetchone()
                        if not doc_row:
                            self._send_json({"error": "Документ не найден"}, status=404)
                            return
                        people = [PersonEntry(**p) for p in body.get("people") or []]
                        page_obj = PageAnalysis(
                            page_number=page_num,
                            doc_type=body.get("doc_type") or "other",
                            date_text=body.get("date_text") or "",
                            year=body.get("year"),
                            act_or_case_number=body.get("act_or_case_number") or "",
                            archive_ref=body.get("archive_ref") or "",
                            places=body.get("places") or [],
                            people=people,
                            summary=body.get("summary") or "",
                            confidence=body.get("confidence") or "high",
                        )
                        db.save_page_analysis(doc_id, doc_row["title"], page_obj)
                    finally:
                        db.close()
                    self._send_json({"ok": True})
                    return

                self.send_error(HTTPStatus.NOT_FOUND)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)

    return Handler


def run_web_ui(db_path: Path, host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    scan_mgr = ScanManager()
    server = ThreadingHTTPServer((host, port), make_handler(db_path, scan_mgr))
    url = f"http://{host}:{port}"
    print(f"Archivision Web UI v{__version__} запущен: {url} (Ctrl+C для выхода)", flush=True)
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановка сервера...")
    finally:
        server.server_close()
