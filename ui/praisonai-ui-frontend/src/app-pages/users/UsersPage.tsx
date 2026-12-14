/**
 * Users (ragbase, frontend-kb-users-pages Task 10): the admin's account page —
 * the table from GET /api/v1/users, account creation (password typed masked
 * and checked against bcrypt's 72-byte cap before POSTing), and per-row
 * disable/enable, password reset and admin promote/demote via PATCH; an
 * account never manages itself (the server's 409 backs the disabled items).
 * The page is adminOnly in the manifest (the server filters it out for
 * everyone else); this page still gates itself off /api/auth/status.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { CircleAlert, MoreHorizontal, Plus, UserRound } from 'lucide-react'
import { ListDetail, type ListColumn } from '@/components/page/ListDetail'
import { Checkbox } from '@/components/ui/checkbox'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Spinner } from '@/components/ui/spinner'
import { cn } from '@/lib/utils'
import { notify } from '@/sdk/notify'
import { fetchJson } from '@/sdk/services'
import { ago, fullTime, useJson, useNow } from '../shared'
import { Pill } from '../ui'
import { Modal, ModalActions } from '../Modal'
import { needsAdminGate, pwTooLong, userRows, type UserRow } from './model'

interface Confirm { title: string; text: string; action: string; run(): Promise<unknown>; done: string }
const message = (e: unknown) => (e instanceof Error ? e.message : String(e))

function StateBlock({ icon, title, line, action, alert }: { icon: ReactNode; title: string; line: ReactNode; action?: ReactNode; alert?: boolean }) {
  return (
    <div role={alert ? 'alert' : undefined} className="flex w-full flex-col items-center gap-3 py-8 text-center">
      <span aria-hidden className={cn('flex size-10 items-center justify-center rounded-lg [&_svg]:size-5', alert ? 'bg-danger-soft text-destructive' : 'bg-muted text-muted-foreground')}>{icon}</span>
      <p className="m-0 text-base font-medium text-foreground">{title}</p>
      <p className="m-0 max-w-sm text-sm text-muted-foreground">{line}</p>
      {action}
    </div>
  )
}

/** ListDetail row: the account with a string id. */
type UserLRow = Omit<UserRow, 'id'> & { id: string }

function UsersPage() {
  const list = useJson<unknown>('/api/v1/users')
  const status = useJson<{ authenticated?: boolean; username?: string; is_admin?: boolean }>('/api/auth/status')
  const rows = useMemo(() => userRows(list.data), [list.data])
  const now = useNow()
  const [creating, setCreating] = useState(false)
  const [resetting, setResetting] = useState<UserLRow | null>(null)
  const [confirm, setConfirm] = useState<Confirm | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const skeleton = (list.loading && !list.data) || (status.loading && !status.data)
  const gated = !status.loading && !status.error && needsAdminGate(status.data)
  const me = status.data?.username ?? ''
  const { reload } = list
  const refresh = useCallback(() => reload(), [reload])

  const run = async (c: Confirm) => {
    setNotice(null)
    try {
      await c.run()
      refresh()
      void notify(c.done, { type: 'success' })
    } catch (e) {
      setNotice(`${c.action}失败：${message(e)}`)
    }
  }
  const askToggleDisabled = (row: UserLRow) =>
    setConfirm({
      title: row.disabled ? `启用「${row.username}」？` : `停用「${row.username}」？`,
      text: row.disabled
        ? '启用后该账号可重新登录，旧密码仍有效。'
        : '停用后该账号的登录立即失效（已签发的令牌一并作废）。',
      action: row.disabled ? '启用' : '停用',
      done: row.disabled ? '账号已启用' : '账号已停用',
      run: () => fetchJson(`/api/v1/users/${row.id}`, { method: 'PATCH', body: { disabled: !row.disabled } }),
    })
  const askToggleAdmin = (row: UserLRow) =>
    setConfirm({
      title: row.isAdmin ? `取消「${row.username}」的管理员？` : `把「${row.username}」设为管理员？`,
      text: row.isAdmin ? '取消后该账号只能管理自己的知识库。' : '管理员可创建账号并管理全部用户。',
      action: row.isAdmin ? '取消管理员' : '设为管理员',
      done: row.isAdmin ? '已取消管理员' : '已设为管理员',
      run: () => fetchJson(`/api/v1/users/${row.id}`, { method: 'PATCH', body: { is_admin: !row.isAdmin } }),
    })

  const timeCell = (r: UserLRow) =>
    Number.isFinite(r.created) ? (
      <time className="whitespace-nowrap text-muted-foreground" dateTime={new Date(r.created).toISOString()} title={fullTime(r.created)}>{ago(r.created, now)}</time>
    ) : (
      <span className="text-tier-3">—</span>
    )
  const nameCell = (r: UserLRow) => (
    <span className="flex min-w-0 items-center gap-2.5">
      <span aria-hidden className="flex size-6 shrink-0 items-center justify-center rounded-sm bg-muted text-muted-foreground [&_svg]:size-3.5"><UserRound /></span>
      <span className="flex min-w-0 flex-col">
        <span className="block truncate font-medium text-foreground">{r.username}</span>
        {r.username === me && <span className="text-xs font-normal text-tier-3">当前登录</span>}
      </span>
    </span>
  )
  const columns: ListColumn<UserLRow>[] = skeleton
    ? (['用户名', '管理员', '状态', '创建'] as const).map((label, i) => ({ key: label, label, align: i > 0 ? ('end' as const) : undefined, render: () => <Skeleton className={cn('inline-block h-4 align-middle', i === 0 ? 'w-32' : 'w-12')} /> }))
    : [
        { key: 'username', label: '用户名', render: nameCell },
        { key: 'admin', label: '管理员', align: 'end', render: (r: UserLRow) => (r.isAdmin ? <Pill tone="ok">管理员</Pill> : <span className="text-tier-3">—</span>) },
        { key: 'status', label: '状态', align: 'end', render: (r: UserLRow) => (r.disabled ? <Pill tone="bad">已停用</Pill> : <Pill tone="ok">正常</Pill>) },
        { key: 'created', label: '创建', align: 'end', render: timeCell },
        { key: 'actions', label: '', align: 'end', render: (r: UserLRow) => {
          const self = r.username === me
          return (
            <DropdownMenu>
              <DropdownMenuTrigger asChild><Button variant="ghost" size="icon-sm" aria-label={`更多「${r.username}」操作`} className="text-muted-foreground"><MoreHorizontal aria-hidden /></Button></DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem disabled={self} onSelect={() => askToggleDisabled(r)}>{r.disabled ? '启用账号' : '停用账号'}</DropdownMenuItem>
                <DropdownMenuItem onSelect={() => setResetting(r)}>重置密码</DropdownMenuItem>
                <DropdownMenuItem disabled={self} onSelect={() => askToggleAdmin(r)}>{r.isAdmin ? '取消管理员' : '设为管理员'}</DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          )
        } },
      ]

  const toolbar = (
    <span className="flex items-center gap-1">
      <span className="flex-1" />
      <Button size="sm" onClick={() => setCreating(true)}><Plus aria-hidden />新建账号</Button>
    </span>
  )
  const outline = (label: string, onClick: () => void) => <Button size="sm" variant="outline" onClick={onClick}>{label}</Button>
  const empty = gated ? (
    <StateBlock alert icon={<CircleAlert />} title="需要管理员权限" line="此页面仅管理员可见。" />
  ) : list.error && !list.data ? (
    <StateBlock alert icon={<CircleAlert />} title="账号加载失败" line={list.error} action={outline('重试', refresh)} />
  ) : (
    <StateBlock icon={<UserRound />} title="还没有其他账号" line="新建账号后，同事即可登录并管理自己的知识库。" action={<Button size="sm" onClick={() => setCreating(true)}><Plus aria-hidden />新建账号</Button>} />
  )

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col" data-aiui-app-page="users">
      {notice && <p role="alert" className="m-0 mt-3 rounded-md bg-danger-soft px-3 py-2 text-sm text-destructive">{notice}</p>}
      <ListDetail<UserLRow>
        label="用户管理"
        columns={columns}
        rows={skeleton ? Array.from({ length: 4 }, (_, i) => ({ id: `u-${i}`, username: '', isAdmin: false, disabled: false, created: Number.NaN })) : rows.map((r) => ({ ...r, id: String(r.id) }))}
        toolbar={toolbar}
        empty={empty}
      />
      <CreateUserDialog open={creating} onClose={() => setCreating(false)} onNotice={setNotice} onSaved={() => { setCreating(false); refresh(); void notify('账号已创建', { type: 'success' }) }} />
      <ResetPasswordDialog row={resetting} onClose={() => setResetting(null)} onNotice={setNotice} onSaved={() => { setResetting(null); void notify('密码已重置，该账号旧登录已失效', { type: 'success' }) }} />
      <Modal open={!!confirm} onOpenChange={(o) => !o && setConfirm(null)} title={confirm?.title ?? ''} description={confirm?.text}>
        <ModalActions>
          <Button variant="outline" onClick={() => setConfirm(null)}>取消</Button>
          <Button variant="destructive" onClick={() => { if (confirm) void run(confirm); setConfirm(null) }}>{confirm?.action}</Button>
        </ModalActions>
      </Modal>
    </div>
  )
}

/** The password field, its 72-byte hint and the shared busy/error wiring. */
function PasswordField({ value, onChange }: { value: string; onChange(v: string): void }) {
  const long = pwTooLong(value)
  return (
    <label className="flex flex-col gap-1.5 text-sm font-medium text-foreground">
      密码
      <Input type="password" value={value} onChange={(e) => onChange(e.target.value)} placeholder="登录密码" aria-invalid={long || undefined} />
      {long && <span className="text-xs font-normal text-destructive">密码过长（UTF-8 编码超 72 字节）</span>}
    </label>
  )
}

function CreateUserDialog({ open, onClose, onNotice, onSaved }: { open: boolean; onClose(): void; onNotice(text: string | null): void; onSaved(): void }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [isAdmin, setIsAdmin] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const field = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (open) return
    setUsername('')
    setPassword('')
    setIsAdmin(false)
    setError(null)
  }, [open])

  const save = async () => {
    setBusy(true)
    setError(null)
    try {
      await fetchJson('/api/v1/users', { body: { username: username.trim(), password, is_admin: isAdmin } })
      onSaved()
    } catch (e) {
      setError(message(e))
      onNotice(null)
    } finally {
      setBusy(false)
    }
  }
  const label = 'flex flex-col gap-1.5 text-sm font-medium text-foreground'
  return (
    <Modal open={open} onOpenChange={(o) => !o && onClose()} title="新建账号" description="对方用此账号登录后，管理自己的知识库。" onOpenAutoFocus={(e) => { e.preventDefault(); field.current?.focus() }}>
      <form className="flex flex-col gap-4" onSubmit={(e) => { e.preventDefault(); if (username.trim() && password && !pwTooLong(password) && !busy) void save() }}>
        <label className={label}>
          用户名 <span className="font-normal text-tier-3">（最长 50）</span>
          <Input ref={field} value={username} maxLength={50} onChange={(e) => setUsername(e.target.value)} placeholder="bob" />
        </label>
        <PasswordField value={password} onChange={setPassword} />
        <label className="flex items-center gap-2 text-sm font-medium text-foreground">
          <Checkbox checked={isAdmin} onCheckedChange={(v) => setIsAdmin(v === true)} />设为管理员
        </label>
        {error && <p role="alert" className="m-0 text-sm text-destructive">{error}</p>}
        <ModalActions>
          <Button type="button" variant="outline" onClick={onClose}>取消</Button>
          <Button type="submit" disabled={!username.trim() || !password || pwTooLong(password) || busy}>{busy && <Spinner size="sm" />}创建</Button>
        </ModalActions>
      </form>
    </Modal>
  )
}

function ResetPasswordDialog({ row, onClose, onNotice, onSaved }: { row: UserLRow | null; onClose(): void; onNotice(text: string | null): void; onSaved(): void }) {
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    if (!row) return
    setPassword('')
    setError(null)
  }, [row])

  const save = async () => {
    if (!row) return
    setBusy(true)
    setError(null)
    try {
      await fetchJson(`/api/v1/users/${row.id}`, { method: 'PATCH', body: { password } })
      onSaved()
    } catch (e) {
      setError(message(e))
      onNotice(null)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Modal open={!!row} onOpenChange={(o) => !o && onClose()} title="重置密码" description={row ? `「${row.username}」的旧登录将立即失效。` : undefined}>
      <form className="flex flex-col gap-4" onSubmit={(e) => { e.preventDefault(); if (password && !pwTooLong(password) && !busy) void save() }}>
        <PasswordField value={password} onChange={setPassword} />
        {error && <p role="alert" className="m-0 text-sm text-destructive">{error}</p>}
        <ModalActions>
          <Button type="button" variant="outline" onClick={onClose}>取消</Button>
          <Button type="submit" disabled={!password || pwTooLong(password) || busy}>{busy && <Spinner size="sm" />}重置</Button>
        </ModalActions>
      </form>
    </Modal>
  )
}

export default UsersPage
