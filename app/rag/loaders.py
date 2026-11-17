"""文档加载器：pdf/docx/xlsx/md/txt → 统一 LoadedDocument(text, is_markdown)。"""
from dataclasses import dataclass
from pathlib import Path

from docx import Document
from openpyxl import load_workbook
from pypdf import PdfReader


class UnsupportedFormatError(Exception):
    """不支持的文件格式（API 层映射为 415）。"""


@dataclass
class LoadedDocument:
    text: str
    is_markdown: bool


SUPPORTED_EXTS: frozenset[str] = frozenset(
    {".pdf", ".docx", ".xlsx", ".md", ".markdown", ".txt"}
)


def load_file(path: Path) -> LoadedDocument:
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_EXTS:
        raise UnsupportedFormatError(f"不支持的文件格式: {suffix}")

    if suffix == ".pdf":
        text = "\n\n".join(page.extract_text() or "" for page in PdfReader(path).pages)
        return LoadedDocument(text=text, is_markdown=False)

    if suffix == ".docx":
        text = "\n".join(p.text for p in Document(str(path)).paragraphs)
        return LoadedDocument(text=text, is_markdown=False)

    if suffix == ".xlsx":
        wb = load_workbook(path, read_only=True)
        ws = wb.active
        lines = [
            "\t".join("" if cell is None else str(cell) for cell in row)
            for row in ws.iter_rows(values_only=True)
        ]
        wb.close()
        return LoadedDocument(text="\n".join(lines), is_markdown=False)

    # .md / .markdown / .txt
    text = path.read_text(encoding="utf-8", errors="replace")
    return LoadedDocument(text=text, is_markdown=suffix in {".md", ".markdown"})
