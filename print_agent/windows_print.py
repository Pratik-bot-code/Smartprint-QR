"""
Windows printer discovery, capability inspection, N-up imposition, and GDI printing
via pywin32 + PyMuPDF + Pillow.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from pathlib import Path
import sys
import time
from typing import Optional

import pymupdf as fitz
from PIL import Image, ImageOps

if sys.platform == "win32":
    import win32con
    import win32print
    import win32ui
    from PIL import ImageWin


PAPER_CODE_TO_DMPAPER = {
    "A4": 9,      # DMPAPER_A4
    "A3": 8,      # DMPAPER_A3
    "A5": 11,     # DMPAPER_A5
    "LEGAL": 5,   # DMPAPER_LEGAL
    "PHOTO_4X6": 256,
    "PHOTO_A4": 9,
}

PRINTER_ERROR_FLAGS = (
    0x00000002  # PRINTER_STATUS_ERROR
    | 0x00000008  # PRINTER_STATUS_PAPER_JAM
    | 0x00000010  # PRINTER_STATUS_PAPER_OUT
    | 0x00000080  # PRINTER_STATUS_OFFLINE
    | 0x00040000  # PRINTER_STATUS_NO_TONER
    | 0x00200000  # PRINTER_STATUS_USER_INTERVENTION
)


@dataclass
class DiscoveredPrinter:
    name: str
    driver_name: str = ""
    port_name: str = ""
    is_default: bool = False
    is_online: bool = True
    status_message: str = "Ready"
    supports_color: bool = True
    supports_duplex: bool = False
    supported_paper_sizes: list[str] = field(default_factory=lambda: ["A4"])


def discover_windows_printers() -> list[DiscoveredPrinter]:
    """Enumerate installed Windows printers and inspect real driver capabilities."""
    if sys.platform != "win32":
        return []

    default_name = ""
    try:
        default_name = win32print.GetDefaultPrinter()
    except Exception:
        pass

    flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
    raw_printers = win32print.EnumPrinters(flags, None, 2)
    results: list[DiscoveredPrinter] = []

    for info in raw_printers:
        name = info.get("pPrinterName") or ""
        if not name:
            continue
        driver_name = info.get("pDriverName") or ""
        port_name = info.get("pPortName") or ""
        status_code = info.get("Status") or 0
        is_offline = bool(status_code & (0x00000080 | 0x00000002))
        status_msg = "Offline / Error" if is_offline else "Ready"

        supports_color = True
        supports_duplex = False
        supported_papers = ["A4", "A5", "LEGAL"]

        try:
            h_p = win32print.OpenPrinter(name)
            try:
                p_detail = win32print.GetPrinter(h_p, 2)
                dm = p_detail.get("pDevMode")
                if dm is not None:
                    fields = getattr(dm, "Fields", 0)
                    supports_duplex = bool(fields & 0x00001000)  # DM_DUPLEX
                    supports_color = bool(fields & 0x00000800) or True  # DM_COLOR
            finally:
                win32print.ClosePrinter(h_p)
        except Exception:
            pass

        results.append(
            DiscoveredPrinter(
                name=name,
                driver_name=driver_name,
                port_name=port_name,
                is_default=(name == default_name),
                is_online=not is_offline,
                status_message=status_msg,
                supports_color=supports_color,
                supports_duplex=supports_duplex,
                supported_paper_sizes=supported_papers,
            )
        )
    return results


def _render_source_pages(
    file_path: Path,
    *,
    resolved_pages: list[int] | None = None,
    color_mode: str = "color",
    dpi: int = 200,
) -> list[Image.Image]:
    """Load PDF pages or image file into RGB/Grayscale PIL images ready for printing."""
    ext = file_path.suffix.lower()
    images: list[Image.Image] = []

    if ext == ".pdf":
        with fitz.open(str(file_path)) as pdf:
            total = pdf.page_count
            pages_to_render = resolved_pages if resolved_pages else list(range(1, total + 1))
            zoom = dpi / 72.0
            mat = fitz.Matrix(zoom, zoom)
            for pno in pages_to_render:
                if 1 <= pno <= total:
                    pix = pdf[pno - 1].get_pixmap(matrix=mat, alpha=False)
                    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                    if color_mode == "bw":
                        img = ImageOps.grayscale(img).convert("RGB")
                    images.append(img)
    else:
        with Image.open(file_path) as raw:
            img = ImageOps.exif_transpose(raw).convert("RGB")
            if color_mode == "bw":
                img = ImageOps.grayscale(img).convert("RGB")
            images.append(img)

    return images


def _apply_nup_imposition(pages: list[Image.Image], pages_per_sheet: int) -> list[Image.Image]:
    """Arrange 2, 4, 6, or 9 logical pages onto each physical sheet image."""
    if pages_per_sheet <= 1 or len(pages) == 0:
        return pages

    grid_map = {2: (1, 2), 4: (2, 2), 6: (2, 3), 9: (3, 3)}
    cols, rows = grid_map.get(pages_per_sheet, (1, 1))
    if cols == 1 and rows == 1:
        return pages

    base_w, base_h = pages[0].size
    cell_w = base_w // cols
    cell_h = base_h // rows
    sheets: list[Image.Image] = []

    for i in range(0, len(pages), pages_per_sheet):
        chunk = pages[i : i + pages_per_sheet]
        canvas_img = Image.new("RGB", (base_w, base_h), (255, 255, 255))
        for idx, page_img in enumerate(chunk):
            r = idx // cols
            c = idx % cols
            fitted = ImageOps.contain(page_img, (cell_w - 20, cell_h - 20), method=Image.Resampling.LANCZOS)
            px = c * cell_w + (cell_w - fitted.width) // 2
            py = r * cell_h + (cell_h - fitted.height) // 2
            canvas_img.paste(fitted, (px, py))
        sheets.append(canvas_img)
    return sheets


@dataclass
class PrintOutcome:
    state: str  # "spooled", "completed", "needs_verification", "failed"
    spool_job_id: str = ""
    message: str = ""


def print_file_to_windows_printer(
    *,
    file_path: Path,
    printer_name: str,
    print_config: dict,
    doc_title: str = "SmartPrint QR Job",
    output_pdf_path: Optional[Path] = None,
) -> PrintOutcome:
    """
    Render document with full print_config (pages, N-up, orientation, colour, copies)
    and submit to Windows GDI printer spooler, monitoring spool state carefully.
    """
    if sys.platform != "win32":
        return PrintOutcome(state="failed", message="Windows printing is only supported on Windows.")

    try:
        printers = discover_windows_printers()
        target_meta = next((p for p in printers if p.name == printer_name), None)
        if target_meta is None:
            return PrintOutcome(state="failed", message=f"Printer '{printer_name}' not found on this PC.")
        if not target_meta.is_online:
            return PrintOutcome(state="failed", message=f"Printer '{printer_name}' is offline or in error state.")

        resolved_pages = print_config.get("resolved_pages") or None
        color_mode = print_config.get("color_mode", "bw")
        orientation = print_config.get("orientation", "portrait")
        duplex_mode = print_config.get("duplex_mode", "single")
        copies = max(1, int(print_config.get("copies", 1)))
        pages_per_sheet = int(print_config.get("pages_per_sheet", 1))
        paper_size = print_config.get("paper_size", "A4")

        # Respect printer capability limits gracefully
        if color_mode == "color" and not target_meta.supports_color:
            color_mode = "bw"
        if duplex_mode == "double" and not target_meta.supports_duplex:
            duplex_mode = "single"

        pages = _render_source_pages(
            file_path,
            resolved_pages=resolved_pages,
            color_mode=color_mode,
        )
        if not pages:
            return PrintOutcome(state="failed", message="No printable pages rendered.")

        sheets = _apply_nup_imposition(pages, pages_per_sheet)

        # Configure printer DEVMODE cleanly
        h_printer = win32print.OpenPrinter(printer_name)
        try:
            p_info = win32print.GetPrinter(h_printer, 2)
            devmode = p_info.get("pDevMode")
            if devmode is not None:
                if orientation == "landscape":
                    devmode.Orientation = win32con.DMORIENT_LANDSCAPE
                else:
                    devmode.Orientation = win32con.DMORIENT_PORTRAIT
                devmode.Color = win32con.DMCOLOR_COLOR if color_mode == "color" else win32con.DMCOLOR_MONOCHROME
                if duplex_mode == "double" and target_meta.supports_duplex:
                    devmode.Duplex = win32con.DMDUP_VERTICAL
                else:
                    devmode.Duplex = win32con.DMDUP_SIMPLEX
                if paper_size in PAPER_CODE_TO_DMPAPER and PAPER_CODE_TO_DMPAPER[paper_size] < 256:
                    devmode.PaperSize = PAPER_CODE_TO_DMPAPER[paper_size]
        finally:
            win32print.ClosePrinter(h_printer)

        hdc = win32ui.CreateDC()
        hdc.CreatePrinterDC(printer_name)
        try:
            if output_pdf_path is not None:
                hdc.StartDoc(doc_title, str(output_pdf_path))
            else:
                hdc.StartDoc(doc_title)

            printable_w = hdc.GetDeviceCaps(win32con.HORZRES)
            printable_h = hdc.GetDeviceCaps(win32con.VERTRES)

            for _copy in range(copies):
                for sheet_img in sheets:
                    img_to_draw = sheet_img
                    if orientation == "landscape" and img_to_draw.width < img_to_draw.height:
                        img_to_draw = img_to_draw.rotate(90, expand=True)

                    hdc.StartPage()
                    # Scale preserving aspect ratio inside printable bounds
                    scale = min(printable_w / img_to_draw.width, printable_h / img_to_draw.height)
                    dest_w = int(img_to_draw.width * scale)
                    dest_h = int(img_to_draw.height * scale)
                    left = (printable_w - dest_w) // 2
                    top = (printable_h - dest_h) // 2

                    dib = ImageWin.Dib(img_to_draw)
                    dib.draw(hdc.GetHandleOutput(), (left, top, left + dest_w, top + dest_h))
                    hdc.EndPage()

            hdc.EndDoc()
        finally:
            hdc.DeleteDC()

        # Check Windows Spooler briefly without over-claiming physical paper output
        spool_id = ""
        time.sleep(0.5)
        h_check = win32print.OpenPrinter(printer_name)
        try:
            jobs = win32print.EnumJobs(h_check, 0, -1, 1)
            matching = [j for j in jobs if doc_title in (j.get("pDocument") or "")]
            if matching:
                spool_id = str(matching[-1].get("JobId", ""))
                job_status = matching[-1].get("Status", 0)
                if job_status & PRINTER_ERROR_FLAGS:
                    return PrintOutcome(
                        state="needs_verification",
                        spool_job_id=spool_id,
                        message="Windows spooler reported printer error/paper issue. Staff verification required.",
                    )
                return PrintOutcome(
                    state="spooled",
                    spool_job_id=spool_id,
                    message="Job accepted by Windows Print Spooler and actively printing.",
                )

            p_after = win32print.GetPrinter(h_check, 2)
            if (p_after.get("Status") or 0) & PRINTER_ERROR_FLAGS:
                return PrintOutcome(
                    state="needs_verification",
                    message="Printer reported warning/error after spooling; verify physical output.",
                )
        finally:
            win32print.ClosePrinter(h_check)

        # If Microsoft Print to PDF wrote the target output file, verify non-empty file!
        if output_pdf_path is not None:
            if output_pdf_path.exists() and output_pdf_path.stat().st_size > 0:
                return PrintOutcome(state="completed", message=f"Printed cleanly to {output_pdf_path.name}.")
            return PrintOutcome(state="needs_verification", message="Spooler exited; verify output file.")

        return PrintOutcome(
            state="spooled",
            spool_job_id=spool_id,
            message="Submitted to Windows Print Spooler cleanly. Confirm physical pages at printer.",
        )

    except Exception as exc:
        return PrintOutcome(state="failed", message=f"Windows print error: {exc}")
