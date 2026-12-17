"""AIUI 前端静态产物伺服：SPA 注入 HTML、不可变缓存、契约路径 JSON 404 守卫。

移植自 Langchain-Chatchat 打样 chatchat/server/aiui/static_ui.py，3 处适配：
① boot JSON version 取 ragbase __version__；② 注入脚本额外把 api_token 写入前端
token 存储 key（sessionStorage `aiui_gateway_token`，Task 0 Step 4 实测）；③ 默认
目录 app/aiui_static（env AIUI_STATIC_DIR 可覆盖，测试用）。

用法（必须在所有 include_router 之后、web mount 之前调用——计划路由顺序硬约束）：
    register_aiui_static(app)                    # 默认目录 app/aiui_static
    register_aiui_static(app, static_dir=Path)   # 注入目录（测试/自定义）

注入的启动 HTML 必须含 `data-aiui-shell="react"` 与 `#aiui-boot` JSON，
否则前端会加载 legacy 文档壳（白屏根因，见计划 Review Focus #1）。
"""
import json
import logging
import os
import re
from pathlib import Path

from fastapi import Depends
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.requests import Request

from app import __version__
from app.core.config import get_settings
from app.security import get_current_user

logger = logging.getLogger(__name__)

# 属于服务契约的前缀：未注册的请求返回 JSON 404，绝不返回 HTML。
# （打样列表裁剪：/v1 /media /img /mcp /tools 为 chatchat 专属，ragbase 无此路径；
#  ragbase 自有 API 全部在 /api/* 下。）
_API_PREFIXES = ("/api", "/run", "/cancel", "/starters", "/welcome", "/agents", "/sessions")

# 与前端 src/lib/auth.ts TOKEN_STORAGE_KEY 一致（Task 0 Step 4 实测）
_TOKEN_KEY = "aiui_gateway_token"

# 终审 I3：hash 资产带内容 hash → 明确时长 + immutable
_IMMUTABLE = "public, max-age=31536000, immutable"

# P1 终审 I6：无 hash 入口必须显式禁启发式缓存（no-cache = 可缓存但每次 revalidate；
# 无头时浏览器可按 Last-Modified 启发式缓存旧入口，部署后短窗口拿旧 bundle）
_ENTRY_REVALIDATE = "no-cache"

# vite 内容 hash 文件名（如 chunk-BG1_WlBC.js / index-C3u3vZAP.css）；
# 入口 index.js / index.css 无 hash → 必须 revalidate（P1 E2E 发现）
_HASHED_ASSET = re.compile(r"-[A-Za-z0-9_-]{8,}\.(?:js|css)$")


def _is_hashed_asset(filename: str) -> bool:
    return bool(_HASHED_ASSET.search(filename))


def _entry_cache_control(filename: str) -> str:
    """hash chunk → immutable；无 hash 入口 → no-cache（显式 revalidate）。"""
    return _IMMUTABLE if _is_hashed_asset(filename) else _ENTRY_REVALIDATE


def _js_escape(serialized: str) -> str:
    """对已 JSON 序列化的字符串把 < > & 转成 \\uXXXX——防止注入值（如被污染的
    api_token）提前闭合 </script> 破坏文档结构（终审 I3）。"""
    return (serialized
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))


def _default_static_dir() -> Path:
    """生产默认：<repo>/app/aiui_static；env AIUI_STATIC_DIR 可覆盖（测试/自定义）。"""
    env = os.environ.get("AIUI_STATIC_DIR")
    if env:
        return Path(env).resolve()
    return Path(__file__).resolve().parents[2] / "app" / "aiui_static"


def render_index(static_dir: Path) -> str:
    """读取 dist 的 index.html 并注入 app 外壳启动数据 + api_token。"""
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    html = re.sub(r"<html[^>]*>", '<html lang="zh-CN" data-aiui-shell="react">', html, count=1)
    boot = {"sdk": 1, "version": __version__, "style": "app"}
    inject = (
        f'<script id="aiui-boot" type="application/json">{_js_escape(json.dumps(boot, ensure_ascii=False))}</script>'
        '<script>window.__AIUI_BUILD__="ragbase-aiui";</script>'
    )
    token = get_settings().api_token
    if token:
        # 登录适配（plan Task 3）：仅当 sessionStorage 无令牌时写入——用户显式
        # 登录（JWT）后刷新页面，身份不被 api_token 覆盖回主密钥（注入在
        # HTML 头、登录写入在后，时序上注入先跑，判空是唯一的守护点）。
        inject += (
            f'<script>try{{if(!sessionStorage.getItem("{_TOKEN_KEY}"))'
            f'sessionStorage.setItem("{_TOKEN_KEY}",{_js_escape(json.dumps(token))})}}'
            "catch(e){}</script>"
        )
    return html.replace("</head>", inject + "</head>", 1)


class _ImmutableStaticFiles(StaticFiles):
    """带内容 hash 的 chunk 文件名 → 永久缓存（终审 I3：带明确 max-age）。

    P1 E2E 修正：入口 index.js/index.css 无 hash 文件名 → 不得 immutable，
    否则部署后浏览器永久缓存旧入口、拉旧 bundle（用户必须硬刷新才能见新版）。"""

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = _entry_cache_control(Path(path).name)
        return response


def _is_api_path(url_path: str) -> bool:
    # 路由参数捕获的路径不含前导斜杠，先归一化再比对
    p = "/" + url_path.lstrip("/")
    return any(p == prefix or p.startswith(prefix + "/") for prefix in _API_PREFIXES)


def register_aiui_static(app, static_dir: Path | None = None) -> None:
    """挂载前端产物并注册 SPA 兜底路由。缺产物时只保留 JSON 404 守卫并放行启动。"""
    static_dir = Path(static_dir).resolve() if static_dir else _default_static_dir()
    has_bundle = (static_dir / "index.html").is_file()
    if not get_settings().api_token:
        logger.warning("aiui: api_token 未配置——启动 HTML 不注入 token，前端 /api/* 契约将 401")

    if has_bundle:
        assets = static_dir / "assets"
        if assets.is_dir():
            app.mount("/assets", _ImmutableStaticFiles(directory=assets), name="aiui-assets")
        for sub in ("plugins", "dashboard-plugins"):
            sub_dir = static_dir / sub
            if sub_dir.is_dir():
                app.mount(f"/{sub}", StaticFiles(directory=sub_dir), name=f"aiui-{sub}")

    @app.api_route(
        "/{full_path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
        include_in_schema=False,
        dependencies=[Depends(get_current_user)],  # /api/* 未知路径 401 不回归（P0 测试钉住）
    )
    async def aiui_fallback(full_path: str, request: Request):
        # 1) 契约路径：永远 JSON 404，不吞进 SPA（/api/* 在到达此路由前已被全局守卫拦）
        if _is_api_path(full_path):
            return JSONResponse({"error": "not found", "path": f"/{full_path}"}, status_code=404)
        # 2) 非 GET 的未知路径没有"页面"语义
        if request.method != "GET":
            return JSONResponse({"error": "method not allowed", "path": f"/{full_path}"}, status_code=405)
        # 3) 真实静态文件（防目录穿越：resolve 后必须仍在 static_dir 内——
        #    终审 Minor 顺手修：relative_to 代替 startswith 字符串前缀判断）
        if has_bundle and full_path:
            try:
                candidate = (static_dir / full_path).resolve()
                candidate.relative_to(static_dir)
                if candidate.is_file():
                    name = full_path.replace("\\", "/").rsplit("/", 1)[-1]
                    headers = {"Cache-Control": _entry_cache_control(name)} if full_path.replace("\\", "/").startswith("assets/") else None
                    return FileResponse(candidate, headers=headers)
            except (OSError, ValueError):
                pass
        # 4) 其余 GET → 注入启动数据的 SPA HTML（含 token → 终审 I3 no-store）；
        #    无产物则 JSON 404
        if has_bundle:
            return HTMLResponse(render_index(static_dir),
                                headers={"Cache-Control": "no-store"})
        return JSONResponse({"error": "aiui static bundle not found", "dir": str(static_dir)}, status_code=404)
