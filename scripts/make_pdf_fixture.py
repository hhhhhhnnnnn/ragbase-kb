"""一次性生成 PDF 测试夹具：python scripts/make_pdf_fixture.py

pypdf 只能读不能写带文字的 PDF，故手工构造最小合法 PDF（Helvetica 内置字体 + ASCII 文本，
无需嵌入字体）。已在计划编写时验证：extract_text 输出 'RAGBASE PDF FIXTURE 123'。
"""
from pathlib import Path


def build_pdf(path, text):
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
    ]
    stream = f"BT /F1 14 Tf 72 720 Td ({text}) Tj ET".encode()
    objs.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objs)+1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs)+1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode()
    Path(path).write_bytes(bytes(out))


if __name__ == "__main__":
    Path("tests/fixtures").mkdir(parents=True, exist_ok=True)
    build_pdf("tests/fixtures/sample.pdf", "RAGBASE PDF FIXTURE 123")
    print("wrote tests/fixtures/sample.pdf")
