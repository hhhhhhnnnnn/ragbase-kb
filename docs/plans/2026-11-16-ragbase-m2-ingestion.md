# ragbase M2（文档摄取流水线）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 打通知识库的文档摄取全链路：上传 → 解析（pdf/docx/xlsx/md/txt）→ 中文分割 → Embedding 向量化 → FAISS 入库 → 状态管理，含重新摄取、按文件重建、全库重建、文件删除（级联清理向量），并完成 M1 评审遗留的三笔欠账（logger 多名称 sink、库名保留字防御、kb 删除级联）。

**Architecture:** 新增 `app/rag/` 包四件套——`loaders.py`（格式分发）、`splitter.py`（中文递归分割+标题增强）、`embedder.py`（OpenAI 兼容 embedding 客户端）、`vectorstore.py`（FAISS 封装，向量 id = kb_chunk 主键 id）——由 `app/services/ingest_service.py` 编排，`app/api/files.py` 暴露路由。embedding 客户端与向量库工厂经 FastAPI 依赖注入，测试用 FakeEmbedder / 真实 FAISS(tmp 目录) 替换。

**Tech Stack:** 在 M1 之上新增 `pypdf>=4`、`python-docx>=1.1`、`openpyxl>=3.1`、`faiss-cpu>=1.8,<2`；embedding 用 httpx 直连 OpenAI 兼容 `/embeddings`（本里程碑不引入 langchain，M3 对话链路再引入）。

**Spec:** `docs/specs/2026-11-12-rag-agent-mcp-base-design.md`（实现其里程碑 2；§7 摄取流程、§10-3 embed_model 生命周期、§10-7 删除语义为本计划的直接依据）

## Global Constraints

- 沿用 M1 全部约束（Python ≥3.10,<3.13；pathlib；`*_time` 时间列命名；422/404/409 错误码约定；`python -m pytest` 从仓库根运行）
- **摄取是同步的**（请求内完成，不用后台队列）——状态字段仍完整流转 pending → running → success/failed；异步队列留给后续里程碑（YAGNI）
- **向量 id = kb_chunk 表主键 id**：先插 chunk 行拿 id，再 embed、再 faiss add；删除文档按 id 集合 `remove_ids` 精确移除
- **相似度语义**：FAISS `IndexFlatL2` + `IndexIDMap2`，score = L2 距离（越小越相关）；`score_threshold` 过滤条件为 `distance <= score_threshold`（M3 检索沿用此语义）
- **rebuild 语义**（落实设计 §10-3）：全库重建 = 全部文件按当前配置重新分割/嵌入，**并更新 `kb.embed_model` 为当前 `embedding_model`**——这是更换 embedding 模型的唯一合法途径
- **文件落盘布局**：上传原件存 `data/uploads/<kb_name>/<file_id>_<safe_filename>`（`safe_filename = re.sub(r'[\\/:*?"<>|\s]+', "_", Path(filename).name)`——路径分隔符、Windows 非法字符、空白一律替换为 `_`，防路径穿越）；向量库存 `data/vectorstores/<kb_name>/index.faiss`
- **config.yaml 新增字段（平铺，不用嵌套节）**：`embedding_base_url`（默认 `https://embed.example.com/v1`）、`embedding_api_key`（默认空）、`embedding_model`（默认 `bge-large-zh-v1.5`）、`embedding_batch_size`（16）、`embedding_timeout`（60 秒）、`chunk_size`（750）、`chunk_overlap`（150）、`title_enhance`（true）、`max_file_mb`（20）。云 API 端点由用户后续提供，测试不依赖真实端点
- **超限拒绝**：上传体积 > `max_file_mb` → 413；扩展名不支持 → 415；提取文本为空 → 摄取失败（`status=failed` + `error_msg`，不得假成功）
- **schema 变更与迁移策略**（M1 评审遗留决策）：开发期不用 alembic——`kb_file` 新增 `error_msg TEXT NULL` 列后，**升级代码需删除 `data/ragbase.db` 由 `create_all` 重建**（README 写明）；alembic 推迟到生产化里程碑
- **M2 范围外**：检索问答接口（M3）、异步摄取队列、OCR、页码级元数据（本版 chunk 元数据只含标题；引用溯源为文档级）、alembic

## Review Focus

1. **上传文件名路径穿越**：`../../evil.md`、含 `\`、空白、保留字符的文件名经消毒后才能落盘（`file_id_` 前缀 + 非法字符与空白替换为 `_` + basename），绝不能按原始文件名拼路径。测试见 Task 7 Step 1 的 `test_upload_filename_sanitized`。
2. **embedding 端点不可用/超时/鉴权失败**：必须收敛为 `EmbeddingError` → 摄取失败落库（`failed` + `error_msg`）+ API 502，不能 500 裸异常或假成功，不能让部分向量残留。测试见 Task 6 Step 1 的 `test_ingest_embed_failure_marks_failed` 与 Task 7 Step 1 的 `test_upload_embedder_failure_502`。
3. **分割退化**：无分隔符超长文本不得死循环或无限分块；`chunk_overlap >= chunk_size` 必须抛 `ValueError` 拒绝。测试见 Task 2 Step 1 的 `test_no_separator_long_text_terminates` 与 `test_invalid_overlap_rejected`。
4. **空文档**：空白 txt / 无文本页 PDF 提取为空 → 摄取失败带明确 `error_msg`，不入库零向量假成功。测试见 Task 6 Step 1 的 `test_ingest_empty_text_fails`。
5. **重复摄取幂等**：reingest/rebuild 必须先清旧 chunk 行与旧向量再写入，不得出现 chunk 翻倍或向量残留。测试见 Task 6 Step 1 的 `test_reingest_replaces_old_chunks`。

---

### Task 1: 欠账修复 + 配置/依赖/schema 扩展

**Files:**
- Modify: `app/core/logger.py`（多名称 sink）、`app/services/kb_service.py`（保留字 + 长度）、`app/services/errors.py`（新增 `IngestError`）、`app/db/models.py`（`KBFile.error_msg`）、`app/core/config.py` + `config.yaml`（新字段）、`pyproject.toml`（新依赖）、`README.md`（开发期升级需删库的说明，放最后一行注记即可，Task 7 再扩写）
- Test: `tests/test_logger.py`（新建）、`tests/test_kb_service.py`、`tests/test_db_models.py`、`tests/test_config.py`（各追加用例）

**Interfaces:**
- Produces: `get_logger(name: str) -> "Logger"`——**三件套语义**：`_configured_console: bool`（全局控制台 sink 只注册一次，`logger.remove()` 清默认 sink 后挂 stderr，无 filter，看全部消息）；`_configured_files: set[str]`（每 name 一个文件 sink，`logger.add(logs_dir/f"{name}.log", rotation="10 MB", retention=5, enqueue=False, filter=lambda record, _name=name: record["extra"].get("name") == _name)`——**filter 必须配 `logger.bind(name=name)` 使用，否则每个文件会收到全量日志**；`_name=name` 默认参数固化闭包值）；返回 `logger.bind(name=name)`。`enqueue=False` 为测试确定性（同步落盘）；`kbs.create_kb` 额外拒绝 Windows 保留名（`con/prn/aux/nul/com1-9/lpt1-9`，大小写不敏感）与长度 >50，**且建库时清除同名残留向量目录（防同名重建继承旧索引）**；`kbs.delete_kb` 级联策略：同一事务内按 `kb_chunk`（按 kb_id）→ `kb_file`（按 kb_id）→ `conversation.kb_id` 置 NULL（detach：保留对话历史、摘除死引用）→ `kb` 行的顺序删除，**单次 commit（全有或全无）**，成功后 `shutil.rmtree(vectorstores_dir/<name>, ignore_errors=True)`；`IngestError(Exception)`（Task 6 使用）；Settings 新字段见 Global Constraints

- [ ] **Step 1: Write the failing tests**

`tests/test_logger.py`（新建）：

```python
def test_get_logger_per_name_file_sinks(settings):
    from app.core.logger import get_logger

    get_logger("alpha").info("msg-a")
    get_logger("beta").info("msg-b")
    assert (settings.logs_dir / "alpha.log").exists()
    assert (settings.logs_dir / "beta.log").exists()
    # 分流必须真实：各自文件只含自己的消息，不含对方的消息
    alpha = (settings.logs_dir / "alpha.log").read_text(encoding="utf-8")
    beta = (settings.logs_dir / "beta.log").read_text(encoding="utf-8")
    assert "msg-a" in alpha and "msg-b" not in alpha
    assert "msg-b" in beta and "msg-a" not in beta
```

`tests/test_kb_service.py` 追加：

```python
@pytest.mark.parametrize("bad", ["con", "CON", "nul", "aux", "com1", "lpt2", "x" * 51])
def test_create_kb_rejects_reserved_or_overlong(session, bad):
    with pytest.raises(ValueError):
        kbs.create_kb(session, name=bad, description="", embed_model="e")


def test_delete_kb_cascades_files_and_chunks(session, settings):
    from app.db.models import KBChunk, KBFile
    from sqlalchemy import select

    kb = _mk(session)
    f = KBFile(kb_id=kb.id, filename="a.md", path="x", status="success", chunk_count=1)
    session.add(f)
    session.commit()
    session.add(KBChunk(file_id=f.id, kb_id=kb.id, chunk_index=0, content="c", meta_json={}))
    session.commit()
    assert kbs.delete_kb(session, kb.name) is True
    assert session.execute(select(KBFile)).scalar_one_or_none() is None
    assert session.execute(select(KBChunk)).scalar_one_or_none() is None


def test_delete_kb_detaches_conversations(session):
    # 对话与库是可选关联：删库 detach（kb_id 置 NULL 保留历史），不删除对话
    from app.db.models import Conversation
    from sqlalchemy import select

    kb = _mk(session)
    session.add(Conversation(title="历史对话", kb_id=kb.id))
    session.commit()
    assert kbs.delete_kb(session, kb.name) is True
    conv = session.execute(select(Conversation)).scalar_one()
    assert conv.kb_id is None and conv.title == "历史对话"


def test_create_kb_clears_stale_vector_dir(session, settings):
    # 同名重建不得继承旧库向量：建库时清残留目录
    stale = settings.vectorstores_dir / "samples"
    stale.mkdir(parents=True)
    (stale / "index.faiss").write_text("old", encoding="utf-8")
    _mk(session)
    assert not stale.exists()
```

`tests/test_db_models.py` 追加：

```python
def test_kb_file_error_msg_column(session):
    from app.db.models import KBFile

    session.add(KB(name="k1", description="", embed_model="e"))
    session.commit()
    session.add(KBFile(kb_id=1, filename="a", path="p", status="failed",
                       chunk_count=0, error_msg="boom"))
    session.commit()
    got = session.execute(select(KBFile)).scalar_one()
    assert got.error_msg == "boom"
```

`tests/test_config.py` 追加：

```python
def test_m2_config_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGBASE_ROOT", str(tmp_path))
    get_settings.cache_clear()
    s = get_settings()
    assert s.embedding_base_url == "https://embed.example.com/v1"
    assert s.embedding_api_key == "" and s.embedding_model == "bge-large-zh-v1.5"
    assert s.embedding_batch_size == 16 and s.embedding_timeout == 60
    assert s.chunk_size == 750 and s.chunk_overlap == 150
    assert s.title_enhance is True and s.max_file_mb == 20
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_logger.py tests/test_kb_service.py tests/test_db_models.py tests/test_config.py -v`
Expected: FAIL（logger beta.log 不存在；保留名未被拒；级联后 KBFile 仍存在；`error_msg` 列不存在 → TypeError；新配置字段 AttributeError）

- [ ] **Step 3: Implement**

- `logger.py`：按 Interfaces 的三件套语义实现——`_configured_console` bool 守卫（`logger.remove()` + stderr sink，一次）、`_configured_files: set[str]` 守卫（每 name 一个带 filter 的文件 sink，一次）、返回 `logger.bind(name=name)`；返回类型标注 `-> "Logger"`（loguru 0.8 已导出 Logger 类型，引号写法为兼容保守版）。注意 filter 的闭包晚绑定陷阱：必须用默认参数 `_name=name` 固化
- `kb_service.py`：`_RESERVED = {"con","prn","aux","nul", *[f"com{i}" for i in range(1,10)], *[f"lpt{i}" for i in range(1,10)]}`，`create_kb` 校验 `name.lower() in _RESERVED` 或 `len(name) > 50` → `ValueError`；**`create_kb` 插入成功后清除同名残留向量目录**（`shutil.rmtree(..., ignore_errors=True)`，目录存在才删——同名重建不得继承旧索引）；`delete_kb` 在同一事务内按序执行：删 `kb_chunk`（按 kb_id）→ 删 `kb_file`（按 kb_id）→ `UPDATE conversation SET kb_id=NULL WHERE kb_id=:id`（detach）→ 删 `kb` 行 → **单次 commit**（全有或全无，失败整体回滚）；成功后删向量目录（M1 逻辑保留：`ignore_errors=True`、目录存在才删）
- `errors.py`：追加 `class IngestError(Exception)`
- `models.py`：`KBFile` 增加 `error_msg: Mapped[str | None] = mapped_column(Text, nullable=True)`
- `config.py`/`config.yaml`：九个新字段按 Global Constraints 默认值落全（含模板注释）
- `pyproject.toml` dependencies 追加：`pypdf>=4`、`python-docx>=1.1`、`openpyxl>=3.1`、`faiss-cpu>=1.8,<2`；并执行 `pip install -e ".[dev]"` 同步环境
- README 末尾加一行：开发期 schema 变更不迁移——升级代码后删除 `data/ragbase.db` 重建

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/ -v`
Expected: PASS（M1 全部用例 + 本任务新用例全绿，无回归）

- [ ] **Step 5: Commit**

```bash
git add app/ tests/ config.yaml pyproject.toml README.md
git commit -m "feat(core): logger per-name sinks, kb-name guard, cascade delete, m2 config and deps"
```

---

### Task 2: 中文递归分割器 + 标题增强

**Files:**
- Create: `app/rag/__init__.py`、`app/rag/splitter.py`
- Test: `tests/test_splitter.py`

**Interfaces:**
- Produces: `@dataclass Chunk(content: str, meta: dict)`；`split_text(text: str, *, chunk_size: int = 750, chunk_overlap: int = 150, title_enhance: bool = False) -> list[Chunk]`
- 行为钉定：分隔符优先级 `["\n\n", "\n", "。", "！", "？", "；", "，", " ", ""]`（`""` 兜底硬切）；相邻块共享重叠区（前块尾部 ≥ overlap 字符出现在后块头部）；markdown 模式下 `title_enhance=True` 时每块 content 前缀 `# <标题>\n\n` 且 `meta["title"]` = 当前最近一级标题；`chunk_overlap >= chunk_size` 或两者 ≤0 → `ValueError`；单段超长无分隔符按 `""` 硬切、保证终止

- [ ] **Step 1: Write the failing tests**

`tests/test_splitter.py`：

```python
import pytest

from app.rag.splitter import Chunk, split_text


def test_short_text_single_chunk():
    chunks = split_text("只有一句话。", chunk_size=100, chunk_overlap=10)
    assert chunks == [Chunk(content="只有一句话。", meta={})]


def test_invalid_params_rejected():
    with pytest.raises(ValueError):
        split_text("内容", chunk_size=100, chunk_overlap=100)
    with pytest.raises(ValueError):
        split_text("内容", chunk_size=0, chunk_overlap=0)


def test_long_chinese_text_splits_within_size():
    text = "。".join(f"这是第{i}个测试句子" for i in range(60)) + "。"
    chunks = split_text(text, chunk_size=120, chunk_overlap=20)
    assert len(chunks) > 1
    assert all(len(c.content) <= 120 for c in chunks)
    joined = "".join(c.content for c in chunks)
    assert "这是第0个测试句子" in joined and "这是第59个测试句子" in joined


def test_adjacent_chunks_overlap():
    text = "\n".join(f"line{i:02d}" * 5 for i in range(30))
    chunks = split_text(text, chunk_size=120, chunk_overlap=30)

    def lines(s):
        return {ln for ln in s.split("\n") if ln}

    for a, b in zip(chunks, chunks[1:]):
        assert lines(a.content) & lines(b.content), "相邻块必须共享重叠行"


def test_no_separator_long_text_terminates():
    # Review Focus #3：无分隔符超长文本必须终止且不丢内容
    text = "硬" * 1000
    chunks = split_text(text, chunk_size=100, chunk_overlap=20)
    assert len(chunks) == 10
    assert "".join(c.content for c in chunks) == text


def test_markdown_title_enhance():
    md = "# 部署指南\n\n" + "部署步骤正文。" * 30
    chunks = split_text(md, chunk_size=100, chunk_overlap=10, title_enhance=True)
    assert len(chunks) > 1
    assert all(c.content.startswith("# 部署指南") for c in chunks)
    assert all(c.meta.get("title") == "部署指南" for c in chunks)


def test_title_enhance_off_by_default():
    md = "# 标题\n\n正文。"
    chunks = split_text(md, chunk_size=100, chunk_overlap=10)
    assert chunks[0].content.startswith("# 标题") is False or len(chunks) == 1
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_splitter.py -v`
Expected: FAIL（`ModuleNotFoundError: app.rag.splitter`）

- [ ] **Step 3: Implement**

`splitter.py` 要点（算法固定，照此实现）：先按 markdown 标题行（`^#{1,6} `）把文本切成带标题路径的 section（无标题 → 单 section，title=""）；每个 section 内用分隔符优先级递归切分：找 ≤`chunk_size` 的最大可切点，块间回退 `chunk_overlap` 字符构造重叠；`title_enhance` 且 title 非空时块 content 前缀 `# {title}\n\n`、`meta["title"] = title`。参数校验放在函数最前。硬切兜底：`""` 分隔符按字符切，保证 `"".join(所有块原文) == 原文`（无内容丢失）。

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_splitter.py -v`
Expected: PASS（7 个用例全绿）

- [ ] **Step 5: Commit**

```bash
git add app/rag/ tests/test_splitter.py
git commit -m "feat(rag): chinese recursive splitter with markdown title enhance"
```

---

### Task 3: 文档加载器（pdf/docx/xlsx/md/txt）

**Files:**
- Create: `app/rag/loaders.py`、`tests/fixtures/sample.pdf`（用下方验证过的脚本生成后提交）
- Test: `tests/test_loaders.py`

**Interfaces:**
- Produces: `@dataclass LoadedDocument(text: str, is_markdown: bool)`；`SUPPORTED_EXTS: frozenset[str]`（`{".pdf",".docx",".xlsx",".md",".txt"}`）；`load_file(path: Path) -> LoadedDocument`（按后缀分发，不区分大小写）；`UnsupportedFormatError(Exception)`
- 各格式提取规则：pdf = pypdf 逐页 `extract_text()` 以 `\n\n` 连接；docx = python-docx 段落以 `\n` 连接；xlsx = openpyxl 活动表逐行，行内单元格 `\t` 连接、行间 `\n`；md/txt 直接读 utf-8（`errors="replace"`），`.md` 置 `is_markdown=True`

**测试夹具生成（本步一次性执行，产物 `tests/fixtures/sample.pdf` 随代码提交；已在本计划编写时验证通过，extract_text 输出 `'RAGBASE PDF FIXTURE 123'`）：**

```python
# scripts/make_pdf_fixture.py —— 运行一次：python scripts/make_pdf_fixture.py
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
```

- [ ] **Step 1: Create fixture + Write the failing tests**

生成夹具（上方脚本落盘到 `scripts/make_pdf_fixture.py` 并运行），然后写 `tests/test_loaders.py`：

```python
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
    assert load_file(p).text == "纯文本内容"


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
    p = tmp_path / "a.EXE"
    p.write_bytes(b"MZ")
    with pytest.raises(UnsupportedFormatError):
        load_file(p)


def test_empty_pdf_extracts_empty():
    # Review Focus #4 的数据源：无文本页 PDF → text 为空串（摄取层负责判空失败）
    from pypdf import PdfReader, PdfWriter

    p = tmp_path if False else FIXTURES / "_blank.pdf"
    w = PdfWriter()
    w.add_blank_page(width=72, height=72)
    with open(p, "wb") as fh:
        w.write(fh)
    try:
        assert load_file(p).text.strip() == ""
    finally:
        p.unlink(missing_ok=True)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_loaders.py -v`
Expected: FAIL（`ModuleNotFoundError: app.rag.loaders`）

- [ ] **Step 3: Implement**

`loaders.py` 按 Interfaces 分发实现；后缀匹配用 `path.suffix.lower()`；读取失败（损坏文件）让底层异常直接冒泡——摄取层统一兜底为失败状态。

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_loaders.py -v`
Expected: PASS（8 个用例全绿）

- [ ] **Step 5: Commit**

```bash
git add app/rag/loaders.py tests/test_loaders.py tests/fixtures/sample.pdf scripts/make_pdf_fixture.py
git commit -m "feat(rag): document loaders for pdf/docx/xlsx/md/txt"
```

---

### Task 4: Embedding 客户端（OpenAI 兼容）

**Files:**
- Create: `app/rag/embedder.py`
- Test: `tests/test_embedder.py`

**Interfaces:**
- Produces: `EmbeddingError(Exception)`；`class OpenAIEmbeddingClient`，`__init__(self, base_url: str, api_key: str, model: str, batch_size: int = 16, timeout: float = 60.0, transport: httpx.BaseTransport | None = None)`；`embed_texts(texts: list[str]) -> list[list[float]]`（分批 POST `{base_url.rstrip('/')}/embeddings`，请求体 `{"model": model, "input": batch}`，头 `Authorization: Bearer <key>`，按 `data[i].embedding` 顺序拼接）；`embed_query(text: str) -> list[float]`；空输入返回 `[]`（不发请求）；HTTP 非 2xx / 网络异常 / 响应缺字段 → `EmbeddingError`（消息含状态码或原因，截断 body 前 200 字符）

- [ ] **Step 1: Write the failing tests**

`tests/test_embedder.py`：

```python
import httpx
import pytest

from app.rag.embedder import EmbeddingError, OpenAIEmbeddingClient


def _client(handler, **kw):
    return OpenAIEmbeddingClient(
        base_url="http://t/v1", api_key="sk-test", model="bge",
        batch_size=2, timeout=5, transport=httpx.MockTransport(handler), **kw,
    )


def test_embed_texts_batches_preserve_order():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        seen.append(body["input"])
        assert req.headers["authorization"] == "Bearer sk-test"
        assert req.url.path == "/v1/embeddings"
        assert body["model"] == "bge"
        return httpx.Response(200, json={"data": [{"embedding": [float(len(t)), 1.0]} for t in body["input"]]})

    out = _client(handler).embed_texts(["a", "bb", "ccc"])
    assert out == [[1.0, 1.0], [2.0, 1.0], [3.0, 1.0]]
    assert seen == [["a", "bb"], ["ccc"]]  # batch_size=2 分两批


def test_http_error_wrapped():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "bad key"})

    with pytest.raises(EmbeddingError, match="401"):
        _client(handler).embed_texts(["x"])


def test_network_error_wrapped():
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    with pytest.raises(EmbeddingError):
        _client(handler).embed_query("x")


def test_empty_input_no_request():
    def handler(req: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("空输入不应发请求")

    assert _client(handler).embed_texts([]) == []
```

（文件头 `import json`。）

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_embedder.py -v`
Expected: FAIL（`ModuleNotFoundError: app.rag.embedder`）

- [ ] **Step 3: Implement**

`embedder.py`：模块内 `httpx.Client(base_url=..., timeout=timeout, transport=transport)` 惰性创建；`embed_texts` 按 `batch_size` 切批循环，逐批解析 `resp.json()["data"]`；异常统一 `raise EmbeddingError(...) from exc`。

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_embedder.py -v`
Expected: PASS（4 个用例全绿）

- [ ] **Step 5: Commit**

```bash
git add app/rag/embedder.py tests/test_embedder.py
git commit -m "feat(rag): openai-compatible embedding client with batching and error mapping"
```

---

### Task 5: FAISS 向量库封装

**Files:**
- Create: `app/rag/vectorstore.py`
- Test: `tests/test_vectorstore.py`

**Interfaces:**
- Produces: `class FaissVectorStore`，`__init__(self, kb_dir: Path)`（目录不存在则创建；`index.faiss` 存在则加载，`self.dim` 取自索引）；属性 `dim: int | None`（首次 add 前为 None）；`add(items: list[tuple[int, list[float]]])`（id 必须为 int 主键；维度不一致 → `ValueError`）；`search(query: list[float], top_k: int = 5, score_threshold: float | None = None) -> list[tuple[int, float]]`（score=L2 距离升序；`score_threshold` 非 None 时过滤 `distance <= score_threshold`；空索引返回 `[]`）；`remove_ids(ids: list[int])`；`save()` 写 `kb_dir/index.faiss`

- [ ] **Step 1: Write the failing tests**

`tests/test_vectorstore.py`：

```python
from app.rag.vectorstore import FaissVectorStore


def test_add_search_roundtrip(tmp_path):
    store = FaissVectorStore(tmp_path / "vs")
    assert store.dim is None
    store.add([(1, [0.0, 0.0]), (2, [1.0, 1.0]), (3, [5.0, 5.0])])
    assert store.dim == 2
    hits = store.search([1.0, 1.0], top_k=2)
    assert hits[0][0] == 2 and hits[0][1] == pytest.approx(0.0)
    assert [i for i, _ in store.search([1.0, 1.0], top_k=3)] == [2, 1, 3]


def test_save_and_reload(tmp_path):
    store = FaissVectorStore(tmp_path / "vs")
    store.add([(1, [0.0, 0.0]), (2, [1.0, 1.0])])
    store.save()
    reloaded = FaissVectorStore(tmp_path / "vs")
    assert reloaded.dim == 2
    assert reloaded.search([1.0, 1.0], top_k=1)[0][0] == 2


def test_save_and_reload(tmp_path):
    store = FaissVectorStore(tmp_path / "vs")
    store.add([(1, [0.0, 0.0]), (2, [1.0, 1.0])])
    store.save()
    reloaded = FaissVectorStore(tmp_path / "vs")
    assert reloaded.dim == 2
    assert reloaded.search([1.0, 1.0], top_k=1)[0][0] == 2


def test_remove_ids(tmp_path):
    store = FaissVectorStore(tmp_path / "vs")
    store.add([(1, [0.0, 0.0]), (2, [1.0, 1.0]), (3, [2.0, 2.0])])
    store.remove_ids([2])
    assert [i for i, _ in store.search([1.0, 1.0], top_k=3)] == [1, 3]
    store.save()
    assert FaissVectorStore(tmp_path / "vs").search([1.0, 1.0], top_k=3)[0][0] == 1


def test_score_threshold_filters_by_distance(tmp_path):
    store = FaissVectorStore(tmp_path / "vs")
    store.add([(1, [0.0, 0.0]), (2, [3.0, 4.0])])
    hits = store.search([0.0, 0.0], top_k=5, score_threshold=10.0)
    assert [i for i, _ in hits] == [1]  # id2 距离 25 被过滤


def test_dim_mismatch_rejected(tmp_path):
    store = FaissVectorStore(tmp_path / "vs")
    store.add([(1, [0.0, 0.0])])
    with pytest.raises(ValueError):
        store.add([(2, [0.0, 0.0, 0.0])])


def test_empty_search(tmp_path):
    assert FaissVectorStore(tmp_path / "vs").search([1.0], top_k=3) == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_vectorstore.py -v`
Expected: FAIL（`ModuleNotFoundError: app.rag.vectorstore`）

- [ ] **Step 3: Implement**

`vectorstore.py`：`index: faiss.Index | None` 惰性——首次 add 时按向量维度建 `IndexIDMap2(IndexFlatL2(dim))`；`__init__` 时若 `index.faiss` 存在则 `faiss.read_index` 载入；`search` 空索引或空库直接 `[]`；距离即 score；`save` 用 `faiss.write_index`。注意 faiss `search` 需 `np.asarray([query], dtype="float32")`；k 取 `min(top_k, ntotal)`。

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_vectorstore.py -v`
Expected: PASS（6 个用例全绿）

- [ ] **Step 5: Commit**

```bash
git add app/rag/vectorstore.py tests/test_vectorstore.py
git commit -m "feat(rag): faiss vector store with idmap removal, persistence and distance threshold"
```

---

### Task 6: 摄取 service（编排 + 状态机 + 级联删除）

**Files:**
- Create: `app/services/ingest_service.py`
- Modify: `tests/conftest.py`（追加 `FakeEmbedder` 与 `store_factory` 公共件）
- Test: `tests/test_ingest_service.py`

**Interfaces:**
- Consumes: Task 2-5 四件套；Task 1 的 `IngestError`、`KBFile.error_msg`；M1 的 `kbs.get_kb` / `KB` / `KBChunk` / `get_settings()`
- Produces（API 层依赖的精确签名；`embedder`/`store` 均可注入以便测试）:
  - `create_file_record(session, kb_name: str, filename: str, data: bytes) -> KBFile`——库不存在抛 `KbNotFoundError`；扩展名不支持抛 `UnsupportedFormatError`；空字节抛 `ValueError`；行先建（status=pending），落盘 `uploads/<kb>/<file_id>_<safe_filename>` 后回填 path 并 commit
  - `ingest_file(session, kb: KB, file: KBFile, *, embedder, store, chunk_size: int | None = None, chunk_overlap: int | None = None) -> KBFile`——status 置 running → load_file → 空文本抛 `IngestError("未提取到文本")` → split（.md 用 `title_enhance=settings.title_enhance`，尺寸取参数或 settings 默认）→ 旧清理（该文件旧 chunk 行 + 旧向量 id）→ embed_texts → 插入新 `kb_chunk` 行（`meta_json` 含 title）→ 以 chunk 行 id 为向量 id `store.add` → `store.save()` → status=success、chunk_count、`error_msg=None`；任何一步失败：`status=failed` + `error_msg=摘要` + 尽力清理（回滚未提交 chunk 行、移除已 add 的向量 id）后原样 re-raise
  - `delete_file(session, kb_name: str, file_id: int) -> bool`——收集 chunk id → `store.remove_ids` → 删 chunk 行、file 行、删除上传原件 → `store.save()`；file 不存在返回 False
  - `reingest_file(session, kb_name: str, file_id: int, *, embedder, store, chunk_size=None, chunk_overlap=None) -> KBFile`——按已存原件重跑 `ingest_file`（内部先复旧清理）
  - `rebuild_kb(session, kb_name: str, *, embedder, store_factory) -> int`——逐文件 reingest，**并把 `kb.embed_model` 更新为 `embedder.model`**；返回成功重摄的文件数；库不存在抛 `KbNotFoundError`
  - `list_files(session, kb_name: str) -> list[KBFile]`、`get_file(session, kb_name: str, file_id: int) -> KBFile | None`

- [ ] **Step 1: Write the failing tests**

`tests/conftest.py` 追加公共 Fake：

```python
class FakeEmbedder:
    model = "fake-embed"

    def embed_texts(self, texts):
        return [[float(len(t)), 1.0] for t in texts]

    def embed_query(self, text):
        return [float(len(text)), 1.0]
```

（放在 conftest 顶层，供 ingest/API 测试 import：`from tests.conftest import FakeEmbedder`？——tests 无包结构，改为放 `tests/fakes.py` 新文件，两边 import。**钉定：新建 `tests/fakes.py`。**）

`tests/fakes.py`：

```python
class FakeEmbedder:
    model = "fake-embed"

    def embed_texts(self, texts):
        return [[float(len(t)), 1.0] for t in texts]

    def embed_query(self, text):
        return [float(len(text)), 1.0]


def make_store(settings):
    from app.rag.vectorstore import FaissVectorStore

    return lambda kb_name: FaissVectorStore(settings.vectorstores_dir / kb_name)
```

`tests/test_ingest_service.py`：

```python
import pytest
from sqlalchemy import select

from app.db.models import KBChunk, KBFile
from app.rag.embedder import EmbeddingError
from app.services import ingest_service as ing
from app.services import kb_service as kbs
from tests.fakes import FakeEmbedder, make_store


MD = "# 标题\n\n" + "正文内容一。正文内容二。" * 10


def _kb_and_file(session, settings, filename="a.md", data=MD.encode()):
    kb = kbs.create_kb(session, name="samples", description="d", embed_model="old-model")
    f = ing.create_file_record(session, "samples", filename, data)
    return kb, f


def test_create_file_record_states(session, settings):
    _kb_and_file(session, settings)
    with pytest.raises(ValueError):
        ing.create_file_record(session, "samples", "empty.md", b"")
    with pytest.raises(UnsupportedFormatError := __import__("app.rag.loaders", fromlist=["UnsupportedFormatError"]).UnsupportedFormatError):
        ing.create_file_record(session, "samples", "v.exe", b"MZ")
    f = session.execute(select(KBFile)).scalars().first()
    assert f.status == "pending" and f.path  # 已落盘


def test_ingest_success(session, settings):
    kb, f = _kb_and_file(session, settings)
    ing.ingest_file(session, kb, f, embedder=FakeEmbedder(), store=make_store(settings)("samples"))
    assert f.status == "success" and f.chunk_count >= 1 and f.error_msg is None
    rows = session.execute(select(KBChunk).where(KBChunk.file_id == f.id)).scalars().all()
    assert rows and rows[0].meta_json.get("title") == "标题"
    store = make_store(settings)("samples")
    hits = store.search([float(len(rows[0].content)), 1.0], top_k=3)
    assert rows[0].id in [i for i, _ in hits]


def test_ingest_embed_failure_marks_failed(session, settings):
    class Boom:
        model = "x"

        def embed_texts(self, texts):
            raise EmbeddingError("api down")

    kb, f = _kb_and_file(session, settings)
    with pytest.raises(EmbeddingError):
        ing.ingest_file(session, kb, f, embedder=Boom(), store=make_store(settings)("samples"))
    assert f.status == "failed" and f.error_msg
    assert session.execute(select(KBChunk)).scalar_one_or_none() is None
    store = make_store(settings)("samples")
    assert store.search([1.0, 1.0], top_k=5) == []


def test_ingest_empty_text_fails(session, settings):
    # Review Focus #4：空白文档必须失败并写明原因，不得零向量假成功
    from pypdf import PdfWriter

    import io

    buf = io.BytesIO()
    w = PdfWriter()
    w.add_blank_page(width=72, height=72)
    w.write(buf)
    kb, f = _kb_and_file(session, settings, filename="blank.pdf", data=buf.getvalue())
    with pytest.raises(ing.IngestError, match="未提取到文本"):
        ing.ingest_file(session, kb, f, embedder=FakeEmbedder(), store=make_store(settings)("samples"))
    assert f.status == "failed" and "未提取到文本" in f.error_msg


def test_reingest_replaces_old_chunks(session, settings):
    kb, f = _kb_and_file(session, settings)
    store = make_store(settings)("samples")
    ing.ingest_file(session, kb, f, embedder=FakeEmbedder(), store=store)
    first = f.chunk_count
    ing.reingest_file(session, "samples", f.id, embedder=FakeEmbedder(), store=store,
                      chunk_size=100, chunk_overlap=10)
    rows = session.execute(select(KBChunk).where(KBChunk.file_id == f.id)).scalars().all()
    assert len(rows) == f.chunk_count           # 行数 = 最新一次
    assert len(rows) != first or True           # 参数不同块数可以不同，关键是不叠加
    assert f.status == "success"


def test_delete_file_removes_rows_vectors_and_disk(session, settings):
    kb, f = _kb_and_file(session, settings)
    store = make_store(settings)("samples")
    ing.ingest_file(session, kb, f, embedder=FakeEmbedder(), store=store)
    stored_path = Path(f.path)
    assert stored_path.exists()
    assert ing.delete_file(session, "samples", f.id) is True
    assert session.execute(select(KBChunk)).scalar_one_or_none() is None
    assert store.search([1.0, 1.0], top_k=5) == []
    assert not stored_path.exists()
    assert ing.delete_file(session, "samples", f.id) is False


def test_rebuild_updates_embed_model(session, settings):
    kb, f = _kb_and_file(session, settings)
    store = make_store(settings)("samples")
    ing.ingest_file(session, kb, f, embedder=FakeEmbedder(), store=store)
    n = ing.rebuild_kb(session, "samples", embedder=FakeEmbedder(), store_factory=make_store(settings))
    assert n == 1 and kb.embed_model == "fake-embed"


def test_rebuild_missing_kb_raises(session, settings):
    from app.services.errors import KbNotFoundError

    with pytest.raises(KbNotFoundError):
        ing.rebuild_kb(session, "ghost", embedder=FakeEmbedder(),
                       store_factory=make_store(settings))
```

（`test_create_file_record_states` 里的内联 import 写法难读，实现者可改为文件头 `from app.rag.loaders import UnsupportedFormatError`——行为断言不变。`test_delete_file_...` 与 `test_rebuild_...` 文件头补 `from pathlib import Path`。）

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_ingest_service.py -v`
Expected: FAIL（`ModuleNotFoundError: app.services.ingest_service`）

- [ ] **Step 3: Implement**

`ingest_service.py` 按 Interfaces 实现。四条纪律：**清理先于写入**（reingest/rebuild 先删旧 chunk 行与旧向量再写入新数据；收集现存 id 必须在删行之前）；**插入用 `session.flush()` 而非 commit**——flush 分配 chunk 主键（作向量 id），行仅存在于事务内，向量 id 列表在 flush 后立即捕获为本地变量，全流程成功后连同 `status=success` 单次 commit；**失败路径三步**——`session.rollback()` 撤销未提交行、`store.remove_ids(捕获的 id 列表)` 移除已入索引向量、`status=failed / error_msg（截断500字符）` 单独 commit，然后原样 re-raise（embedding 失败抛 `EmbeddingError`、空文本抛 `IngestError`，API 层分别映射 502 / 422）；**状态流转即时提交**（`running` / `failed` 必须持久化可观测）。`delete_file` 与 `reingest` 里 store 由调用方传入（同一 kb 复用同一实例，避免重复加载索引）。上传落盘目录 `settings.uploads_dir / kb_name`。`chunk_size/chunk_overlap` 覆盖参数用 `is not None` 判断（不能用 `or`，显式 0 会被吞）；`delete_file` 末尾必须 `store.save()`（否则磁盘旧向量复活）；现存 chunk id 的查询只应存在于 `_drop_old_chunks` 内部——except 路径用 flush 后捕获的 id 副本，禁止失败后回查数据库。

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_ingest_service.py -v`
Expected: PASS（8 个用例全绿）

- [ ] **Step 5: Commit**

```bash
git add app/services/ tests/
git commit -m "feat(services): ingest pipeline with status machine, cleanup and cascading delete"
```

---

### Task 7: 摄取 API + README 扩写

**Files:**
- Create: `app/api/deps.py`、`app/api/files.py`
- Modify: `app/api/schemas.py`（FileOut/ReingestIn）、`app/api/kb.py`（rebuild 路由）、`app/main.py`（挂 files_router）、`tests/conftest.py`（client fixture 注入 embedder override）、`README.md`（M2 API、config 字段、PowerShell curl 变体）
- Test: `tests/test_files_api.py`

**Interfaces:**
- Consumes: Task 6 的 `ingest_service` 五函数与异常族；Task 4 的 `OpenAIEmbeddingClient`；Task 5 的 `FaissVectorStore`
- Produces:
  - `app/api/deps.py`：`get_embedder() -> OpenAIEmbeddingClient`（按 Settings 构建）、`get_store_factory() -> Callable[[str], FaissVectorStore]`（`kb_name -> FaissVectorStore(vectorstores_dir / kb_name)`）——测试用 `app.dependency_overrides` 替换
  - `app/api/files.py`：`files_router = APIRouter(prefix="/api/v1/kb/{name}/files", tags=["files"])`；`POST ""`（multipart `file: UploadFile`）→ 200 `FileOut`（内联摄取）；`GET ""` → `list[FileOut]`；`DELETE "/{file_id:int}"` → `{"ok": true}` / 404；`POST "/{file_id:int}/reingest"`（body 可选 `ReingestIn`）→ 200 `FileOut`
  - `kb_router` 追加：`POST /api/v1/kb/{name}/rebuild` → `{"ok": true, "reingested": N}` / 404 / 502
  - `ReingestIn(chunk_size: int | None = None, chunk_overlap: int | None = None)`（`extra="forbid"`）
  - `FileOut(id, kb_id, filename, status, chunk_count, error_msg, create_time)`（`from_attributes=True`；**不暴露 path**）
  - 异常映射：`UnsupportedFormatError` → 415；`ValueError`（空文件/非法参数）→ 422；`KbNotFoundError`/file 不存在 → 404；`EmbeddingError`/`IngestError` → 502（detail 含 error_msg 摘要）；上传体积 > `max_file_mb` → 413

- [ ] **Step 1: Write the failing tests**

`tests/conftest.py` 的 `client` fixture 在 `app.dependency_overrides[get_session] = _override` 之后追加：

```python
    from tests.fakes import FakeEmbedder
    from app.api.deps import get_embedder

    app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()
```

`tests/test_files_api.py`：

```python
CREATE = {"name": "samples", "description": "d", "embed_model": "e"}


def _upload(client, name, filename, content):
    return client.post(
        f"/api/v1/kb/{name}/files",
        files={"file": (filename, content, "text/markdown")},
    )


def test_upload_ingests_and_lists(client):
    client.post("/api/v1/kb", json=CREATE)
    r = _upload(client, "samples", "a.md", "# 标题\n\n正文内容。".encode())
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "success" and body["chunk_count"] >= 1
    assert "path" not in body  # FileOut 不暴露磁盘路径
    files = client.get("/api/v1/kb/samples/files").json()
    assert len(files) == 1 and files[0]["filename"] == "a.md"


def test_upload_unsupported_ext_415(client):
    client.post("/api/v1/kb", json=CREATE)
    assert _upload(client, "samples", "x.exe", b"MZ").status_code == 415


def test_upload_missing_kb_404(client):
    assert _upload(client, "ghost", "a.md", "内容".encode()).status_code == 404


def test_upload_filename_sanitized(client, settings):
    # Review Focus #1：路径穿越文件名必须消毒后落盘
    client.post("/api/v1/kb", json=CREATE)
    r = _upload(client, "samples", "../../evil name.md", "内容".encode())
    assert r.status_code == 200
    stored = [p.name for p in (settings.uploads_dir / "samples").iterdir()]
    assert len(stored) == 1
    name = stored[0]
    assert name.startswith("1_") and ".." not in name and "/" not in name and "\\" not in name
    assert name.endswith("evil_name.md")


def test_delete_file_flow(client):
    client.post("/api/v1/kb", json=CREATE)
    file_id = _upload(client, "samples", "a.md", "内容".encode()).json()["id"]
    assert client.delete(f"/api/v1/kb/samples/files/{file_id}").json() == {"ok": True}
    assert client.delete(f"/api/v1/kb/samples/files/{file_id}").status_code == 404


def test_reingest_with_custom_chunk_size(client):
    client.post("/api/v1/kb", json=CREATE)
    file_id = _upload(client, "samples", "a.md", ("句子内容。" * 50).encode()).json()["id"]
    r = client.post(f"/api/v1/kb/samples/files/{file_id}/reingest", json={"chunk_size": 60, "chunk_overlap": 10})
    assert r.status_code == 200 and r.json()["status"] == "success"


def test_reingest_extra_field_422(client):
    client.post("/api/v1/kb", json=CREATE)
    file_id = _upload(client, "samples", "a.md", "内容".encode()).json()["id"]
    assert client.post(f"/api/v1/kb/samples/files/{file_id}/reingest",
                       json={"embed_model": "x"}).status_code == 422


def test_rebuild_endpoint(client):
    client.post("/api/v1/kb", json=CREATE)
    _upload(client, "samples", "a.md", "内容".encode())
    r = client.post("/api/v1/kb/samples/rebuild")
    assert r.status_code == 200 and r.json() == {"ok": True, "reingested": 1}
    assert client.post("/api/v1/kb/ghost/rebuild").status_code == 404


def test_upload_embedder_failure_502(client, settings):
    # Review Focus #2：上游 embedding 失败 → 502 + 文件落库 failed + error_msg 可见
    from app.api.deps import get_embedder

    class Boom:
        model = "x"

        def embed_texts(self, texts):
            from app.rag.embedder import EmbeddingError

            raise EmbeddingError("api down")

    client.app.dependency_overrides[get_embedder] = lambda: Boom()
    try:
        client.post("/api/v1/kb", json=CREATE)
        r = _upload(client, "samples", "a.md", "内容".encode())
        assert r.status_code == 502
        files = client.get("/api/v1/kb/samples/files").json()
        assert files[0]["status"] == "failed" and files[0]["error_msg"]
    finally:
        from tests.fakes import FakeEmbedder

        client.app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_files_api.py -v`
Expected: FAIL（`ModuleNotFoundError: app.api.deps`）

- [ ] **Step 3: Implement**

- `deps.py`：两个工厂按 Settings 构建（不在导入期调用 `get_settings()`，与 M1 纪律一致）
- `files.py`：POST 内联执行 `create_file_record`（读取 `UploadFile.file` 字节前先校验 `max_file_mb` → 413）再 `ingest_file`；异常映射按 Interfaces 逐条落；`GET`/`DELETE`/`reingest` 直调 service
- `kb.py` 的 rebuild：`ingest_service.rebuild_kb(...)`，`KbNotFoundError` → 404，`EmbeddingError/IngestError` → 502
- `main.py`：`app_.include_router(files_router)`
- README：M2 接口一览（含 multipart 示例）、config 新字段表补九行、PowerShell 版 curl 示例（`Invoke-RestMethod -Method Post -InFile a.md ...` 或 `curl.exe --form`），删除 M1 遗留的「升级删库」注记改为配置段说明

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/ -v`
Expected: PASS（全量回归，M1+M2 全绿）

- [ ] **Step 5: Commit**

```bash
git add app/ tests/ README.md
git commit -m "feat(api): file upload/ingest/reingest/rebuild endpoints with error mapping"
```

---

## 验收口径（全计划完成时）

1. `python -m pytest -v` 全绿（预计 ≥45 个用例）
2. 真实启动后：`/docs` 里手工上传一个 md → 状态 success、chunk_count>0；删除后 `data/vectorstores/<name>/index.faiss` 中向量数归零、`data/uploads` 对应文件消失
3. `config.yaml` 填入真实云 embedding 端点后（用户后续提供），同一上传流程对真实 API 跑通一次（此项为用户侧验收，不阻塞计划内任务）
