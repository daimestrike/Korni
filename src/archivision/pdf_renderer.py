from __future__ import annotations

import json
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

from .config import DEFAULT_HOME

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".bmp"}


@dataclass
class RenderedBatch:
    image_path: Path
    page_numbers: List[int]


def _swift_binary_path() -> Path:
    return DEFAULT_HOME / "bin" / "render_pdf"


def ensure_swift_renderer() -> Optional[Path]:
    """Compile the macOS Swift PDFKit renderer once and cache it."""
    if sys.platform != "darwin" or not shutil.which("swiftc"):
        return None
    src = Path(__file__).parent / "swift" / "render_pdf.swift"
    bin_path = _swift_binary_path()
    if bin_path.exists() and bin_path.stat().st_mtime >= src.stat().st_mtime:
        return bin_path
    bin_path.parent.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        ["swiftc", "-O", str(src), "-o", str(bin_path)],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"Failed to compile Swift PDF renderer: {res.stderr}")
    return bin_path


def get_pdf_info(pdf_path: Path) -> Tuple[int, int, int]:
    """Return (page_count, width, height) for a PDF."""
    swift_bin = ensure_swift_renderer()
    if swift_bin:
        res = subprocess.run(
            [str(swift_bin), "info", str(pdf_path)],
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(res.stdout)
        return int(data["page_count"]), int(data["width"]), int(data["height"])

    # Fallback: pdfinfo (poppler)
    if shutil.which("pdfinfo"):
        res = subprocess.run(["pdfinfo", str(pdf_path)], capture_output=True, text=True, check=True)
        pages = 0
        for line in res.stdout.splitlines():
            if line.lower().startswith("pages:"):
                pages = int(line.split(":", 1)[1].strip())
        return pages, 600, 800

    raise RuntimeError(
        "Не найден рендерер PDF: на macOS требуется swiftc (Xcode Command Line Tools), "
        "на Linux — poppler-utils (pdfinfo/pdftoppm)."
    )


def render_pdf_batches(
    pdf_path: Path,
    out_dir: Path,
    mode: str = "full",
    cols: int = 2,
    rows: int = 2,
    start_page: int = 1,
    end_page: Optional[int] = None,
) -> List[RenderedBatch]:
    """Render PDF pages into JPEG contact sheets (or single-page JPEGs if cols=rows=1)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    swift_bin = ensure_swift_renderer()
    if swift_bin:
        cmd = [str(swift_bin), "render", str(pdf_path), str(out_dir), mode, str(cols), str(rows), str(start_page)]
        if end_page is not None:
            cmd.append(str(end_page))
        res = subprocess.run(cmd, capture_output=True, text=True, check=True)
        items = json.loads(res.stdout)
        return [RenderedBatch(image_path=Path(it["path"]), page_numbers=it["pages"]) for it in items]

    # Fallback via pdftoppm + Pillow stitching
    if not shutil.which("pdftoppm"):
        raise RuntimeError("Установите poppler (pdftoppm) или Xcode Command Line Tools (swiftc).")

    raw_dir = out_dir / "_raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    cmd = ["pdftoppm", "-jpeg", "-r", "150", "-f", str(start_page)]
    if end_page is not None:
        cmd.extend(["-l", str(end_page)])
    cmd.extend([str(pdf_path), str(raw_dir / "page")])
    subprocess.run(cmd, check=True)
    images = sorted(raw_dir.glob("page-*.jpg"))
    return stitch_images_to_batches(images, out_dir, cols=cols, rows=rows, start_page=start_page)


def stitch_images_to_batches(
    image_paths: List[Path],
    out_dir: Path,
    cols: int = 2,
    rows: int = 2,
    start_page: int = 1,
) -> List[RenderedBatch]:
    """Pack a list of image files into labeled contact-sheet JPEGs."""
    out_dir.mkdir(parents=True, exist_ok=True)
    per_sheet = max(1, cols * rows)
    batches: List[RenderedBatch] = []

    if per_sheet == 1:
        for idx, img_path in enumerate(image_paths):
            pnum = start_page + idx
            out_file = out_dir / f"sheet_{idx + 1:04d}_p{pnum:04d}.jpg"
            with Image.open(img_path) as im:
                im = im.convert("RGB")
                im.thumbnail((1600, 1600))
                im.save(out_file, "JPEG", quality=82)
            batches.append(RenderedBatch(image_path=out_file, page_numbers=[pnum]))
        return batches

    cell_w, cell_h = 850, 1100
    for b_idx in range(0, len(image_paths), per_sheet):
        chunk = image_paths[b_idx : b_idx + per_sheet]
        page_nums = [start_page + b_idx + i for i in range(len(chunk))]
        sheet = Image.new("RGB", (cols * cell_w, rows * cell_h), (36, 36, 36))
        draw = ImageDraw.Draw(sheet)
        for i, p in enumerate(chunk):
            c = i % cols
            r = i // cols
            x0, y0 = c * cell_w, r * cell_h
            with Image.open(p) as im:
                im = im.convert("RGB")
                im.thumbnail((cell_w - 8, cell_h - 8))
                ox = x0 + (cell_w - im.width) // 2
                oy = y0 + (cell_h - im.height) // 2
                sheet.paste(im, (ox, oy))
            draw.rectangle([x0, y0, x0 + cell_w - 1, y0 + cell_h - 1], outline=(210, 50, 50), width=2)
            label = f" p.{page_nums[i]} "
            draw.rectangle([x0 + 4, y0 + 4, x0 + 96, y0 + 30], fill=(0, 0, 0))
            draw.text((x0 + 8, y0 + 8), label, fill=(255, 255, 0))
        out_file = out_dir / f"sheet_{b_idx // per_sheet + 1:04d}_p{page_nums[0]:04d}-{page_nums[-1]:04d}.jpg"
        sheet.save(out_file, "JPEG", quality=80)
        batches.append(RenderedBatch(image_path=out_file, page_numbers=page_nums))

    return batches


def discover_inputs(target: Path) -> List[Tuple[str, Path, List[Path]]]:
    """
    Discover documents under `target`.
    Returns list of (kind, doc_path, files):
      - ('pdf', pdf_path, [pdf_path])
      - ('image_dir', dir_path, [img1, img2, ...])
      - ('image', img_path, [img_path])
    """
    target = target.expanduser().resolve()
    if target.is_file():
        if target.suffix.lower() == ".pdf":
            return [("pdf", target, [target])]
        if target.suffix.lower() in IMAGE_EXTENSIONS:
            return [("image", target, [target])]
        return []

    results: List[Tuple[str, Path, List[Path]]] = []
    # Find all PDFs recursively
    for pdf in sorted(target.rglob("*.pdf")):
        if not pdf.name.startswith("._"):
            results.append(("pdf", pdf, [pdf]))

    # Find folders that directly contain scanned images
    seen_dirs = set()
    for p in sorted(target.rglob("*")):
        if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS and not p.name.startswith("._"):
            seen_dirs.add(p.parent)
    for d in sorted(seen_dirs):
        imgs = sorted(
            f for f in d.iterdir()
            if f.is_file() and f.suffix.lower() in IMAGE_EXTENSIONS and not f.name.startswith("._")
        )
        if imgs:
            results.append(("image_dir", d, imgs))

    return results
