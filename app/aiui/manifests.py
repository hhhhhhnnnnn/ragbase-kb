"""AIUI 清单与静态配置：MANIFEST / AGENTS（三模式映射）/ STARTERS / WELCOME_MESSAGE。

manifest 字段形状照抄打样样本 ui/praisonai-ui-frontend/dev/mock-manifest.json
（前端外壳启动硬依赖 /api/shell/manifest——缺它整个界面起不来）。
AGENTS 是前端智能体选择器 → ChatIn.mode 的三模式映射：前端只用 name/description，
mode 供 POST /run 网关取用。
"""
from app import __version__

_CHAT_PAGE = {
    "id": "chat",
    "title": "对话",
    "kind": "legacy",
    "icon": "💬",
    "group": "Agent",
    "order": 1,
    "description": "ragbase 对话（rag / agent_with_kb / agent 三模式）",
    "apiEndpoint": "/run",
    "source": "builtin",
    "layout": "full-bleed",
}

_KNOWLEDGE_PAGE = {
    "id": "knowledge",
    "title": "知识库",
    "kind": "native",
    "icon": "📚",
    "group": "知识",
    "order": 5,
    "description": "知识库与文档管理",
    "source": "builtin",
}

_USERS_PAGE = {
    "id": "users",
    "title": "用户管理",
    "kind": "native",
    "icon": "👥",
    "group": "管理",
    "order": 9,
    "description": "账号与权限管理",
    "source": "builtin",
    "adminOnly": True,  # ragbase 扩展：服务端按 principal.is_admin 过滤后才下发
}

MANIFEST = {
    "sdk": 1,
    "version": __version__,
    "style": "app",
    "site": {"title": "ragbase", "logo": ""},
    "layout": {"sidebar": True, "pageHeader": True},
    # 布局声明（上游 app 风格形状）：缺它 shell 落 classic 帧，inLayoutOnly 的
    # React 页面（知识库/用户管理）会回落 LegacyViewHost 变 BlockPage 兜底
    "layouts": {
        "available": [
            {"id": "workbench", "title": "Quiet Workbench", "source": "builtin", "order": 10},
            {"id": "chat", "title": "Chat", "source": "builtin", "order": 20},
            {"id": "chat-canvas", "title": "Chat and Canvas", "source": "builtin", "order": 30},
        ],
        "default": "workbench",
        "userChoice": True,
    },
    "pages": [_CHAT_PAGE, _KNOWLEDGE_PAGE, _USERS_PAGE],
    "blocks": [],
    "toolRenderers": [],
    "plugins": [],
    "legacy": {"customJs": None, "viewsBase": "/plugins/views/"},
}


def visible_pages(principal) -> list[dict]:
    """按身份过滤 adminOnly 页（非 admin 的 manifest 里根本没有该页，前端零改动即隐藏）。"""
    from app.security import Principal

    is_admin = isinstance(principal, Principal) and principal.is_admin
    return [p for p in MANIFEST["pages"] if not p.get("adminOnly") or is_admin]

AGENTS = [
    {"name": "知识库问答", "description": "检索知识库后回答，回答附带引用来源", "mode": "rag"},
    {"name": "知识库+智能体", "description": "知识库检索与工具调用结合", "mode": "agent_with_kb"},
    {"name": "通用智能体", "description": "不绑知识库，纯工具智能体", "mode": "agent"},
]

STARTERS = [
    {"title": "知识库问答", "label": "从知识库找答案", "prompt": "帮我查一下知识库里关于部署的说明"},
    {"title": "联网搜索", "label": "需要时联网查资料", "prompt": "搜索一下 LangGraph 1.x 的 interrupt 用法"},
    {"title": "通用对话", "label": "不依赖知识库", "prompt": "用一句话解释什么是 RAG"},
]

WELCOME_MESSAGE = (
    "你好！我是 ragbase 助手。回答会附带引用来源（来源文件名见消息下方 Sources）；"
    "可在上方切换 知识库问答 / 知识库+智能体 / 通用智能体 三种模式。"
)
