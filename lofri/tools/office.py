"""Native Office artifact tools (no shell / no pip in the Executor)."""

from __future__ import annotations

import io
from typing import Any


class OfficeError(RuntimeError):
    pass


def create_slides(
    *, title: str, slides: list[dict[str, Any]]
) -> tuple[bytes, dict[str, Any]]:
    try:
        from pptx import Presentation
    except ImportError as exc:
        raise OfficeError("python-pptx is not installed") from exc
    if not slides:
        raise OfficeError("slides must not be empty")
    presentation = Presentation()
    cover = presentation.slides.add_slide(presentation.slide_layouts[0])
    cover.shapes.title.text = title
    for index, spec in enumerate(slides, start=1):
        slide = presentation.slides.add_slide(presentation.slide_layouts[1])
        slide.shapes.title.text = str(spec.get("title") or f"Slide {index}")
        body = slide.placeholders[1].text_frame
        bullets = spec.get("bullets") or []
        body.text = str(bullets[0]) if bullets else ""
        for bullet in bullets[1:]:
            body.add_paragraph().text = str(bullet)
    buffer = io.BytesIO()
    presentation.save(buffer)
    return buffer.getvalue(), {"slides": len(presentation.slides)}


def create_document(
    *, title: str, sections: list[dict[str, Any]]
) -> tuple[bytes, dict[str, Any]]:
    try:
        from docx import Document
    except ImportError as exc:
        raise OfficeError("python-docx is not installed") from exc
    document = Document()
    document.add_heading(title, level=0)
    tables = 0
    for section in sections:
        heading = str(section.get("heading") or "")
        if heading:
            document.add_heading(heading, level=1)
        body = str(section.get("body") or "")
        if body:
            document.add_paragraph(body)
        table_spec = section.get("table")
        if isinstance(table_spec, dict):
            headers = [str(cell) for cell in table_spec.get("headers") or []]
            rows = [
                [str(cell) for cell in row] for row in table_spec.get("rows") or []
            ]
            columns = max([len(headers), *(len(row) for row in rows)], default=0)
            if columns:
                table = document.add_table(
                    rows=(1 if headers else 0) + len(rows), cols=columns
                )
                table.style = "Table Grid"
                offset = 1 if headers else 0
                if headers:
                    for index, cell in enumerate(headers):
                        table.cell(0, index).text = cell
                for row_index, row in enumerate(rows):
                    for column_index, cell in enumerate(row):
                        table.cell(row_index + offset, column_index).text = cell
                tables += 1
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue(), {"sections": len(sections), "tables": tables}


def create_workbook(
    *, sheets: list[dict[str, Any]]
) -> tuple[bytes, dict[str, Any]]:
    try:
        from openpyxl import Workbook
    except ImportError as exc:
        raise OfficeError("openpyxl is not installed") from exc
    if not sheets:
        raise OfficeError("sheets must not be empty")
    workbook = Workbook()
    default = workbook.active
    for index, spec in enumerate(sheets):
        sheet = default if index == 0 else workbook.create_sheet()
        sheet.title = str(spec.get("name") or f"Sheet{index + 1}")[:31]
        for row_index, row in enumerate(spec.get("rows") or [], start=1):
            for column_index, value in enumerate(row, start=1):
                sheet.cell(row=row_index, column=column_index, value=value)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue(), {"sheets": len(workbook.sheetnames)}
