// The login page (plan 2026-12-10-praisonai-ui-login Task 2): credentials
// first, the gateway token as the fallback; the left panel previews the
// workbench (explore round 1 "工作台门厅 · 左栏预告（已拼合 A 头部）"). The
// component renders through SSR like the other shell tests; login() runs
// against a stubbed fetch so the request shape and error pass-through are
// real assertions, not mock theater.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

import { login } from './auth'
import { canSubmit, envLine, LoginPage } from './LoginPage'

const render = () => renderToStaticMarkup(createElement(LoginPage, { onAuthenticated: () => {} }))

const withFetch = async (respond: () => Response | Promise<Response>, run: () => Promise<void>) => {
  const original = globalThis.fetch
  globalThis.fetch = (() => respond()) as typeof fetch
  try {
    await run()
  } finally {
    globalThis.fetch = original
  }
}

test('rendered: credentials mode with the merged design', () => {
  const html = render()
  // A-style centered head (KeyRound + title + subtitle).
  assert.match(html, /登录 ragbase/)
  assert.match(html, /使用 ragbase 账号登录后即可使用全部功能/)
  // Credential fields + token fallback.
  assert.match(html, /用户名/)
  assert.match(html, /密码/)
  assert.match(html, /type="password"/)
  assert.match(html, /使用访问令牌/)
  // The workbench preview panel (AGENTS facts, same wording as manifests.py).
  // P2: agent_with_kb 退役 → 两张能力卡（全库融合语义）。
  assert.match(html, /登录后，回到你的工作台/)
  assert.match(html, /知识库问答/)
  assert.match(html, /检索你名下的全部知识库/)
  assert.match(html, /通用智能体/)
  assert.doesNotMatch(html, /知识库\+智能体/)
  // Empty form starts disabled.
  assert.match(html, /disabled/)
})

test('canSubmit: needs both fields and a free lane', () => {
  assert.equal(canSubmit('', 'pw', false), false, 'no username')
  assert.equal(canSubmit('alice', '', false), false, 'no password')
  assert.equal(canSubmit('  ', 'pw', false), false, 'blank username is not a name')
  assert.equal(canSubmit('alice', 'pw', true), false, 'a request is already pending')
  assert.equal(canSubmit('alice', 'pw', false), true)
})

test('envLine: host, short version, transport fact', () => {
  assert.equal(envLine('localhost:8900', '2.0.3'), 'localhost:8900 · ragbase v2.0 · Using HTTP')
  assert.equal(envLine('10.0.0.5:8900', ''), '10.0.0.5:8900 · Using HTTP')
})

test('login: posts credentials to /aiui/auth/login and returns the name', async () => {
  await withFetch(
    () =>
      new Response(
        JSON.stringify({ access_token: 'jwt-abc', token_type: 'bearer', username: 'alice', is_admin: false }),
        { status: 200 },
      ),
    async () => {
      const result = await login('alice', 'pw')
      assert.equal(result.ok, true)
      assert.equal(result.username, 'alice')
    },
  )
})

test('login: sends the JSON body the endpoint expects', async () => {
  const calls: Array<{ url: string; body: unknown }> = []
  const original = globalThis.fetch
  globalThis.fetch = (async (url: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(url), body: JSON.parse(String(init?.body)) })
    return new Response(JSON.stringify({ access_token: 'jwt-abc' }), { status: 200 })
  }) as typeof fetch
  try {
    await login('alice', 'pw')
    assert.equal(calls.length, 1)
    assert.equal(calls[0].url, '/aiui/auth/login')
    assert.deepEqual(calls[0].body, { username: 'alice', password: 'pw' })
  } finally {
    globalThis.fetch = original
  }
})

test('login: surfaces the server detail verbatim on rejection', async () => {
  await withFetch(
    () => new Response(JSON.stringify({ detail: '用户名或密码错误' }), { status: 401 }),
    async () => {
      const result = await login('erin', 'WRONG')
      assert.equal(result.ok, false)
      assert.equal(result.error, '用户名或密码错误')
    },
  )
})

test('login: network failure gets a friendly error, not a throw', async () => {
  const original = globalThis.fetch
  globalThis.fetch = (async () => {
    throw new TypeError('fetch failed')
  }) as typeof fetch
  try {
    const result = await login('alice', 'pw')
    assert.equal(result.ok, false)
    assert.match(result.error || '', /网络|稍后|失败/)
  } finally {
    globalThis.fetch = original
  }
})
