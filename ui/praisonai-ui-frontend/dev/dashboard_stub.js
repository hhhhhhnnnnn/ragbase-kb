/**
 * dashboard_stub.js — mock 的 legacy 视图占位运行时。
 *
 * 前端移植版没有上游 Python server 的 dashboard.js（legacy 运行时），
 * LegacyViewHost 会 import /plugins/dashboard.js 并调用：
 *   initHostRuntime({navigate, palette, approvalUi}) -> Promise<{pages}>
 *   mountView(pageId, el, {page, signal})           -> Promise<cleanup>
 * 本模块按该契约（src/legacy/runtime.ts LegacyModule）给出最小实现，
 * 让 manifest 里 kind=legacy 的页面渲染统一占位卡而不是白屏/报错。
 * 由 dev/mock_server.py 的 GET /plugins/dashboard.js 原样返回。
 */

const STYLE = `
  <style>
    .mock-legacy-card{min-height:100%;display:flex;align-items:center;justify-content:center;padding:48px 24px;
      box-sizing:border-box;font-family:inherit;color:#18181b;background:transparent}
    .mock-legacy-inner{max-width:520px;width:100%;border:1px solid #e4e4e7;border-radius:16px;background:#fff;
      padding:32px;box-shadow:0 1px 2px rgb(0 0 0 / 0.04)}
    .mock-legacy-icon{font-size:28px;line-height:1;margin-bottom:16px}
    .mock-legacy-title{margin:0;font-size:20px;font-weight:600;letter-spacing:-0.02em}
    .mock-legacy-meta{margin:4px 0 0;font-size:12px;color:#71717a}
    .mock-legacy-desc{margin:14px 0 0;font-size:14px;line-height:1.6;color:#3f3f46}
    .mock-legacy-endpoint{margin:16px 0 0;padding:8px 12px;border-radius:8px;background:#f4f4f5;
      font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;color:#18181b;word-break:break-all}
    .mock-legacy-note{margin:16px 0 0;padding-top:16px;border-top:1px dashed #e4e4e7;font-size:12px;line-height:1.6;color:#71717a}
    .mock-legacy-note strong{color:#18181b;font-weight:500}
  </style>`

function esc(v) {
  return String(v == null ? '' : v)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
}

export async function initHostRuntime(_opts) {
  // 上游在这里装载主题/审批流/插件清单；占位运行时无事可做。
  return { pages: [] }
}

export async function mountView(pageId, el, opts) {
  const page = (opts && opts.page) || {}
  const title = page.title || pageId
  const icon = page.icon || '🧩'
  const group = page.group || ''
  const desc = page.description || ''
  const api = page.apiEndpoint || ''
  el.innerHTML =
    STYLE +
    `<div class="mock-legacy-card" data-mock-placeholder="${esc(pageId)}">
      <div class="mock-legacy-inner">
        <div class="mock-legacy-icon">${esc(icon)}</div>
        <h1 class="mock-legacy-title">${esc(title)}</h1>
        <p class="mock-legacy-meta">${esc([group, pageId].filter(Boolean).join(' · '))}</p>
        ${desc ? `<p class="mock-legacy-desc">${esc(desc)}</p>` : ''}
        ${api ? `<div class="mock-legacy-endpoint">apiEndpoint: ${esc(api)}</div>` : ''}
        <p class="mock-legacy-note">
          <strong>Mock 说明</strong>：该页面是 legacy 视图（上游由 Python server 的
          dashboard.js 运行时渲染），前端移植版未包含该运行时；mock 环境显示此占位卡。
          侧边栏中带 React 实现的页面（Chat、Overview、Sessions、Agents、Knowledge、Logs、
          Config、Cron、Connect、API）均为完整渲染。
        </p>
      </div>
    </div>`
  return function cleanup() {
    el.innerHTML = ''
  }
}
