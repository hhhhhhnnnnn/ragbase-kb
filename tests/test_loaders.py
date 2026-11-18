from pathlib import Path

import pytest

from app.rag.loaders import LoadedDocument, UnsupportedFormatError, load_file

FIXTURES = Path(__file__).parent / "fixtures"


def test_load_md(tmp_path):
    p = tmp_path / "a.md"
    p.write_text("# 标题\n正文内容", encoding="utf-8")
    doc = load_file(p)
    assert isinstance(doc, LoadedDocument)
    assert "正文内容" in doc.text and doc.is_markdown is True


def test_load_txt(tmp_path):
    p = tmp_path / "a.txt"
    p.write_text("纯文本内容", encoding="utf-8")
    doc = load_file(p)
    assert doc.text == "纯文本内容"
    assert doc.is_markdown is False  # txt 不触发标题增强


def test_load_pdf_fixture():
    doc = load_file(FIXTURES / "sample.pdf")
    assert "RAGBASE PDF FIXTURE 123" in doc.text
    assert doc.is_markdown is False


def test_load_docx(tmp_path):
    from docx import Document

    p = tmp_path / "a.docx"
    d = Document()
    d.add_paragraph("DOCX 正文一段")
    d.add_paragraph("DOCX 正文二段")
    d.save(p)
    text = load_file(p).text
    assert "DOCX 正文一段" in text and "DOCX 正文二段" in text


def test_load_xlsx(tmp_path):
    from openpyxl import Workbook

    p = tmp_path / "a.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.append(["姓名", "张三"])
    ws.append(["城市", "杭州"])
    wb.save(p)
    text = load_file(p).text
    assert "姓名" in text and "杭州" in text


def test_unsupported_ext(tmp_path):
    p = tmp_path / "a.EXE"  # 顺带钉住后缀大小写不敏感
    p.write_bytes(b"MZ")
    with pytest.raises(UnsupportedFormatError):
        load_file(p)


def test_empty_pdf_extracts_empty(tmp_path):
    # Review Focus #4 的数据源：无文本页 PDF → text 为空串（判空失败是 ingest 层的职责）
    from pypdf import PdfWriter

    p = tmp_path / "_blank.pdf"
    w = PdfWriter()
    w.add_blank_page(width=72, height=72)
    with open(p, "wb") as fh:
        w.write(fh)
    assert load_file(p).text.strip() == ""


def test_supported_exts_constant():
    from app.rag.loaders import SUPPORTED_EXTS

    assert {".pdf", ".docx", ".xlsx", ".md", ".txt"} <= set(SUPPORTED_EXTS)
