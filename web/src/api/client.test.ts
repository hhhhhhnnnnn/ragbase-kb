import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, apiFetch, authHeaders, readApiError, setStoredToken } from './client'

describe('readApiError', () => {
  it('normalizes FastAPI 422 detail array into readable string (RF#2)', async () => {
    const resp = new Response(
      JSON.stringify({
        detail: [{ loc: ['body', 'url'], msg: 'Field required', type: 'missing' }],
      }),
      { status: 422 },
    )
    const err = await readApiError(resp)
    expect(err.status).toBe(422)
    expect(err.detail).toContain('url: Field required')
  })

  it('keeps plain-string detail as-is', async () => {
    const resp = new Response(JSON.stringify({ detail: '会话不存在: 9' }), { status: 404 })
    const err = await readApiError(resp)
    expect(err.status).toBe(404)
    expect(err.detail).toBe('会话不存在: 9')
  })

  it('falls back to HTTP status when body has no detail', async () => {
    const resp = new Response('', { status: 502 })
    const err = await readApiError(resp)
    expect(err.status).toBe(502)
    expect(err.detail).toContain('502')
  })
})

describe('apiFetch 鉴权头与 401 事件 (M7)', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('存有令牌时附带 Authorization: Bearer', async () => {
    vi.stubGlobal('localStorage', { getItem: () => 'tk-1', setItem: vi.fn() })
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({}), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    await apiFetch('/api/v1/kb')
    const init = fetchMock.mock.calls[0]?.[1] as RequestInit
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tk-1')
  })

  it('无令牌时不带 Authorization 键', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({}), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    await apiFetch('/api/v1/kb')
    expect((fetchMock.mock.calls[0]?.[1] as RequestInit).headers).not.toHaveProperty('Authorization')
  })

  it('setStoredToken 写入 ragbase-token 键', () => {
    const setItem = vi.fn()
    vi.stubGlobal('localStorage', { getItem: () => '', setItem })
    setStoredToken('tk-x')
    expect(setItem).toHaveBeenCalledWith('ragbase-token', 'tk-x')
  })

  it('401 响应广播 ragbase:unauthorized 并抛 ApiError(401)', async () => {
    const dispatch = vi.fn()
    vi.stubGlobal('window', { dispatchEvent: dispatch })
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: '未授权' }), { status: 401 })),
    )
    const err = (await apiFetch('/api/v1/kb').catch((e) => e)) as ApiError
    expect(err.status).toBe(401)
    expect(dispatch).toHaveBeenCalledTimes(1)
    expect((dispatch.mock.calls[0]?.[0] as CustomEvent).type).toBe('ragbase:unauthorized')
  })

  it('非 401 错误不广播事件', async () => {
    const dispatch = vi.fn()
    vi.stubGlobal('window', { dispatchEvent: dispatch })
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: 'x' }), { status: 500 })),
    )
    await apiFetch('/api/v1/kb').catch(() => {})
    expect(dispatch).not.toHaveBeenCalled()
  })
})

describe('authHeaders（XHR 上传等手动设头场景）', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('存有令牌时返回 Bearer 头', () => {
    vi.stubGlobal('localStorage', { getItem: () => 'tk-9', setItem: vi.fn() })
    expect(authHeaders()).toEqual({ Authorization: 'Bearer tk-9' })
  })

  it('无令牌时返回空对象', () => {
    expect(authHeaders()).toEqual({})
  })
})
