/**
 * The sign-in page (plan 2026-12-10-praisonai-ui-login Task 2): credentials
 * first, the gateway token as the fallback. The shell shows it before its
 * manifest loads (shell/ShellApp, boot.status === 'auth').
 *
 * Design = explore round 1 "工作台门厅 · 左栏预告（已拼合 A 头部）"
 * (explore/manifest.json, confirmed 2026-12-11): a 45/55 split — the left
 * panel previews the workbench with the three AGENTS modes, the right column
 * keeps TokenGate's centered head and form grammar verbatim. Narrow screens
 * collapse to the form alone. The panel's wording mirrors app/aiui/
 * manifests.py AGENTS — keep the two in sync.
 */
import { useId, useState, type FormEvent } from 'react'
import { Bot, KeyRound, Search, Wrench } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { login, verifyAndStoreToken } from '@/lib/auth'

const CAPABILITIES = [
  { icon: Search, title: '知识库问答', text: '检索知识库后回答，回答附带引用来源' },
  { icon: Wrench, title: '知识库+智能体', text: '知识库检索与工具调用结合' },
  { icon: Bot, title: '通用智能体', text: '不绑知识库，纯工具智能体' },
] as const

/** A submit is allowed only with a name, a password, and a free lane. */
export function canSubmit(username: string, password: string, pending: boolean): boolean {
  return username.trim().length > 0 && password.length > 0 && !pending
}

/** The mono fact line under the preview panel: host, short version, transport. */
export function envLine(host: string, version: string): string {
  const parts = [host]
  const short = version ? version.split('.').slice(0, 2).join('.') : ''
  if (short) parts.push(`ragbase v${short}`)
  parts.push('Using HTTP')
  return parts.join(' · ')
}

function bootVersion(): string {
  try {
    const el = document.getElementById('aiui-boot')
    const data = el?.textContent ? (JSON.parse(el.textContent) as { version?: string }) : null
    return typeof data?.version === 'string' ? data.version : ''
  } catch {
    return ''
  }
}

export function LoginPage({ onAuthenticated }: { onAuthenticated: () => void }) {
  const titleId = useId()
  const usernameId = useId()
  const passwordId = useId()
  const tokenId = useId()
  const errorId = useId()
  const [mode, setMode] = useState<'credentials' | 'token'>('credentials')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [token, setToken] = useState('')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')

  const submitCredentials = async (e: FormEvent) => {
    e.preventDefault()
    if (!canSubmit(username, password, pending)) return
    setPending(true)
    setError('')
    const result = await login(username, password)
    setPending(false)
    if (result.ok) onAuthenticated()
    else setError(result.error || '登录失败，请稍后再试')
  }

  const submitToken = async (e: FormEvent) => {
    e.preventDefault()
    if (!token.trim() || pending) return
    setPending(true)
    setError('')
    const ok = await verifyAndStoreToken(token)
    setPending(false)
    if (ok) onAuthenticated()
    else setError('服务端未接受此令牌。')
  }

  const host = typeof window === 'undefined' || !window.location.host ? 'localhost:8900' : window.location.host
  const line = envLine(host, typeof document === 'undefined' ? '' : bootVersion())

  const errorLine = error ? (
    <p id={errorId} role="alert" className="text-sm text-destructive">
      {error}
    </p>
  ) : undefined

  return (
    <div
      className="aiui-app grid min-h-dvh w-full grid-cols-1 items-stretch bg-background lg:grid-cols-[45%_55%]"
      data-aiui-boot="auth"
    >
      <aside
        className="hidden flex-col justify-between border-r bg-muted/40 p-10 lg:flex xl:p-12"
        aria-hidden="true"
      >
        <div className="flex items-center gap-2.5">
          <span className="flex size-8 items-center justify-center rounded-lg bg-foreground text-base font-semibold leading-none text-background">
            P
          </span>
          <span className="text-sm font-semibold tracking-tight text-foreground">ragbase</span>
        </div>
        <div>
          <h2 className="text-3xl font-bold tracking-tight text-foreground">登录后，回到你的工作台</h2>
          <p className="mt-2.5 max-w-[40ch] text-sm leading-relaxed text-muted-foreground">
            会话、知识库与工具都在这里：答案附带引用来源，模式随时切换。
          </p>
          <ul className="mt-8 flex flex-col gap-4">
            {CAPABILITIES.map(({ icon: Icon, title, text }) => (
              <li key={title} className="flex items-start gap-3.5">
                <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                  <Icon className="size-4" />
                </span>
                <div>
                  <h3 className="text-sm font-semibold text-foreground">{title}</h3>
                  <p className="mt-0.5 text-[13px] leading-snug text-muted-foreground">{text}</p>
                </div>
              </li>
            ))}
          </ul>
        </div>
        <p className="font-mono text-xs text-muted-foreground">{line}</p>
      </aside>
      <main className="flex items-center justify-center px-4 py-12">
        <div className="flex w-full max-w-sm flex-col gap-4">
          <div className="flex flex-col items-center gap-2 text-center">
            <KeyRound aria-hidden="true" className="size-6 text-muted-foreground" />
            <h1 id={titleId} className="text-base font-medium text-foreground">
              登录 ragbase
            </h1>
            <p className="text-sm text-muted-foreground">使用 ragbase 账号登录后即可使用全部功能</p>
          </div>
          {mode === 'credentials' ? (
            <form onSubmit={submitCredentials} className="flex flex-col gap-4" aria-labelledby={titleId}>
              <div className="flex flex-col gap-2">
                <label htmlFor={usernameId} className="text-sm font-medium text-foreground">
                  用户名
                </label>
                <Input
                  id={usernameId}
                  type="text"
                  autoComplete="username"
                  autoFocus
                  placeholder="你的 ragbase 用户名"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  aria-invalid={error ? true : undefined}
                  aria-describedby={error ? errorId : undefined}
                />
              </div>
              <div className="flex flex-col gap-2">
                <label htmlFor={passwordId} className="text-sm font-medium text-foreground">
                  密码
                </label>
                <Input
                  id={passwordId}
                  type="password"
                  autoComplete="current-password"
                  placeholder="••••••••"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  aria-invalid={error ? true : undefined}
                  aria-describedby={error ? errorId : undefined}
                />
              </div>
              {errorLine}
              <Button type="submit" disabled={!canSubmit(username, password, pending)}>
                {pending ? '登录中…' : '登录'}
              </Button>
              <div className="flex items-center gap-3 text-xs text-muted-foreground" role="separator">
                <span className="h-px flex-1 bg-border" aria-hidden="true" />
                或
                <span className="h-px flex-1 bg-border" aria-hidden="true" />
              </div>
              <Button
                type="button"
                variant="outline"
                onClick={() => {
                  setMode('token')
                  setError('')
                }}
              >
                使用访问令牌
              </Button>
            </form>
          ) : (
            <form onSubmit={submitToken} className="flex flex-col gap-4" aria-labelledby={titleId}>
              <div className="flex flex-col gap-2">
                <label htmlFor={tokenId} className="text-sm font-medium text-foreground">
                  访问令牌
                </label>
                <Input
                  id={tokenId}
                  type="password"
                  autoComplete="current-password"
                  autoFocus
                  placeholder="粘贴服务端启动时打印的访问令牌"
                  value={token}
                  onChange={(e) => setToken(e.target.value)}
                  aria-invalid={error ? true : undefined}
                  aria-describedby={error ? errorId : undefined}
                />
              </div>
              {errorLine}
              <Button type="submit" disabled={!token.trim() || pending}>
                {pending ? '检查中…' : '继续'}
              </Button>
              <Button
                type="button"
                variant="outline"
                onClick={() => {
                  setMode('credentials')
                  setError('')
                }}
              >
                使用账号登录
              </Button>
            </form>
          )}
        </div>
      </main>
    </div>
  )
}
