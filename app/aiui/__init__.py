"""AIUI 网关包：PraisonAIUI 前端接入 ragbase（计划 docs/superpowers/plans/2026-12-10-praisonai-ui-gateway.md）。

aiui_router = 契约 REST + POST /run 网关（后续任务追加 gateway/static_ui 模块）。
"""
from app.aiui.ui_routes import aiui_router

__all__ = ["aiui_router"]
