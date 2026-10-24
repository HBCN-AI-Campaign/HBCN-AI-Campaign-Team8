"""Bounded PDFium image-location hints, not visibility or OCR-quality decisions.

All module PDFium use shares this lock: upstream forbids concurrent calls even
on different documents. No PDF handles escape these functions.
"""
from __future__ import annotations

import io
import math
import threading
from contextlib import closing


PDFIUM_LOCK = threading.Lock()


def locate_images(content: bytes, page_count: int, *, max_objects=5000, max_images=100, max_depth=12):
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    unavailable = {"method": "pdfium_page_objects_v1", "status": "unavailable", "images": []}
    results = []
    with PDFIUM_LOCK:
        try:
            with pdfium.PdfDocument(content) as document:
                if len(document) != page_count:
                    return [dict(unavailable) for _ in range(page_count)]
                for index in range(page_count):
                    try:
                        with closing(document[index]) as page:
                            width, height = page.get_size()
                            if not all(math.isfinite(v) and 0 < v <= 100000 for v in (width, height)):
                                raise ValueError("invalid page geometry")
                            size = (max(1, round(width)), max(1, round(height)))
                            converter = pdfium.PdfPosConv(page, (0, 0, *size, 0))
                            images, incomplete = [], False
                            for count, obj in enumerate(page.get_objects(max_depth=max_depth), 1):
                                if count > max_objects:
                                    incomplete = True
                                    break
                                if obj.type == raw.FPDF_PAGEOBJ_FORM and obj.level >= max_depth - 1:
                                    incomplete = True
                                if obj.type != raw.FPDF_PAGEOBJ_IMAGE:
                                    continue
                                if len(images) >= max_images:
                                    incomplete = True
                                    break
                                image = {"index": len(images) + 1, "display_bbox": None}
                                images.append(image)
                                try:
                                    bounds = obj.get_bounds()
                                    parent = obj.container
                                    while parent is not None:
                                        bounds = parent.get_matrix().on_rect(*bounds)
                                        parent = parent.container
                                    if not all(math.isfinite(v) for v in bounds):
                                        raise ValueError("invalid image geometry")
                                    left, bottom, right, top = bounds
                                    points = [converter.to_bitmap(x, y) for x, y in
                                              ((left, bottom), (left, top), (right, bottom), (right, top))]
                                    box = [min(p[0] for p in points), min(p[1] for p in points),
                                           max(p[0] for p in points), max(p[1] for p in points)]
                                    # Huge/outside/degenerate objects remain risks without a false map.
                                    if box[0] >= box[2] or box[1] >= box[3] or any(abs(v) > 1_000_000 for v in box):
                                        raise ValueError("unusable image geometry")
                                    image["display_bbox"] = box
                                except Exception:
                                    incomplete = True
                            results.append({"method": "pdfium_page_objects_v1", "status": "incomplete" if incomplete else "located",
                                            "display_size": list(size), "images": images})
                    except Exception:
                        results.append(dict(unavailable))
        except Exception:
            return [dict(unavailable) for _ in range(page_count)]
    return results


def render_page(content: bytes, index: int) -> bytes:
    """Render the existing OCR input under the same lock; no network work here."""
    import pypdfium2 as pdfium

    with PDFIUM_LOCK, pdfium.PdfDocument(content) as document, closing(document[index]) as page:
        if page.get_width() * page.get_height() > 20_000_000:
            raise ValueError("page_too_large")
        bitmap = page.render(scale=1.5)
        try:
            image = bitmap.to_pil()
            try:
                buffer = io.BytesIO()
                image.save(buffer, format="PNG")
                return buffer.getvalue()
            finally:
                image.close()
        finally:
            bitmap.close()
