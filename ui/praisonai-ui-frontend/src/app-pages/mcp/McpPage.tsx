/**
 * MCP connections (ragbase P3, design §5.1 + §7.0): the app shell's page for
 * `mcp` — direction B's card gallery (pagebar title row, filter bar, card
 * grid) with the edit form in a Modal. Admin sees full cards with an enable
 * switch, edit/delete actions and the create dialog (transport-conditional
 * fields); everyone else gets the redacted read-only cards the backend
 * already enforces (McpConnectionPublic).
 *
 * Theme-follow contract (design §7.0): no colours are hardcoded here — every
 * surface goes through the shell tokens, so the page follows theme presets
 * (Pro 靛蓝/蓝/青/石墨) and dark mode. The default preset (Pro Graphite) is
 * the shell's business (themePresets.ts), not this page's.
 */
import { useMemo, useState, type ReactNode } from 'react'
import { CircleAlert, MoreHorizontal, PenLine, Plug, Plus, Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import { cn } from '@/lib/utils'
import { notify } from '@/sdk/notify'
import { fetchJson } from '@/sdk/services'
import { useJson } from '../shared'
import { Pill } from '../ui'
import { Modal, ModalActions } from '../Modal'
import { emptyForm, formComplete, mcpRows, rowToForm, toCreateBody, toUpdateBody, type McpForm, type McpRow } from './model'

const message = (e: unknown) => (e instanceof Error ? e.message : String(e))

function StateBlock({ icon, title, line, action, alert }: { icon: ReactNode; title: string; line: ReactNode; action?: ReactNode; alert?: boolean }) {
  return (
    <div role={alert ? 'alert' : undefined} className="flex w-full flex-col items-center gap-3 py-10 text-center">
      <span aria-hidden className={cn('flex size-10 items-center justify-center rounded-lg [&_svg]:size-5', alert ? 'bg-danger-soft text-destructive' : 'bg-muted text-muted-foreground')}>{icon}</span>
      <p className="m-0 text-base font-medium text-foreground">{title}</p>
      <p className="m-0 max-w-sm text-sm text-muted-foreground">{line}</p>
      {action}
    </div>
  )
}

const tileText = (serverName: string) => (serverName.replace(/[^A-Za-z0-9]/g, '').slice(0, 2).toUpperCase() || 'M')

function CardTile({ serverName, off }: { serverName: string; off?: boolean }) {
  return (
    <span aria-hidden className={cn('flex size-9 shrink-0 items-center justify-center rounded-full text-sm font-semibold', off ? 'bg-muted text-muted-foreground' : 'bg-accent-soft text-foreground')}>
      {tileText(serverName)}
    </span>
  )
}

/** One connection card. Admin gets the live switch and the edit/delete menu. */
function McpCard({ row, admin, onToggle, onEdit, onDelete, busy }: {
  row: McpRow
  admin: boolean
  onToggle(row: McpRow, enabled: boolean): void
  onEdit(row: McpRow): void
  onDelete(row: McpRow): void
  busy: boolean
}) {
  const off = !row.enabled
  return (
    <div className={cn(
      'flex flex-col gap-3 rounded-2xl border border-hairline bg-card px-5 py-4 shadow-xs transition-shadow hover:shadow-md',
      off && 'bg-muted/60',
    )}>
      <div className="flex items-center gap-3">
        <CardTile serverName={row.serverName} off={off} />
        <span className={cn('min-w-0 flex-1 truncate text-[15px] font-semibold tracking-[-0.01em]', off && 'text-muted-foreground')}>{row.serverName}</span>
        {admin ? <Switch checked={row.enabled} disabled={busy} onCheckedChange={(v) => onToggle(row, v)} aria-label={`${row.enabled ? '停用' : '启用'} ${row.serverName}`} /> : null}
      </div>
      <p className="m-0 line-clamp-2 min-h-[2.9em] text-sm leading-normal text-muted-foreground">{row.description || '—'}</p>
      <div className="mt-auto flex items-center gap-2 border-t border-hairline pt-3">
        <Pill tone="info">{row.transport}</Pill>
        <span className="font-mono text-xs text-muted-foreground">{row.timeout}s</span>
        <span className="flex-1" />
        {admin ? (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon-sm" aria-label={`${row.serverName} 的操作`}><MoreHorizontal /></Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onSelect={() => onEdit(row)}><PenLine />编辑…</DropdownMenuItem>
              <DropdownMenuItem variant="destructive" onSelect={() => onDelete(row)}><Trash2 />删除…</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        ) : null}
        {row.enabled ? <Pill tone="ok">已启用</Pill> : <Pill tone="idle">已停用</Pill>}
      </div>
    </div>
  )
}

const LABEL = 'flex flex-col gap-1.5 text-sm font-medium text-foreground'

/** Create/edit dialog: transport-conditional fields, invalid JSON flagged via formComplete. */
function McpDialog({ row, onClose, onSaved }: { row: McpRow | null; onClose(): void; onSaved(): void }) {
  const [form, setForm] = useState<McpForm>(() => (row ? rowToForm(row) : emptyForm()))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const set = (patch: Partial<McpForm>) => setForm((f) => ({ ...f, ...patch }))
  const stdio = form.transport === 'stdio'
  const complete = formComplete(form, form.transport)

  const save = async () => {
    if (!complete) { setError('请补全字段：名称必填，headers/env 需为合法 JSON。'); return }
    setBusy(true)
    setError(null)
    try {
      // 终审 Critical：McpConnectionUpdate extra=forbid——PUT 不带 server_name/transport
      //（改名/换传输 = 删除重建），启停走 PATCH { enabled }。
      await (row
        ? fetchJson(`/api/v1/mcp/${row.id}`, { method: 'PUT', body: toUpdateBody(form, form.transport) })
        : fetchJson('/api/v1/mcp', { body: toCreateBody(form, form.transport) }))
      onSaved()
    } catch (e) {
      setError(message(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal open onOpenChange={(o) => !o && onClose()} title={row ? `编辑连接 ${row.serverName}` : '新建连接'} description="连接为 admin 托管的共享资源；凭据仅 admin 可见。">
      <div className="flex flex-col gap-3.5">
        <div className="flex gap-3.5">
          <label className={cn(LABEL, 'flex-1')}>
            名称
            <Input value={form.serverName} onChange={(e) => set({ serverName: e.target.value })} disabled={!!row} placeholder="如 mysql-prod（字母数字-_，≤50）" title={row ? '建立后不可改名（如需改名请删除重建）' : undefined} />
          </label>
          <label className={cn(LABEL, 'w-56')}>
            传输
            <Select value={form.transport} onValueChange={(v) => set({ transport: v as McpForm['transport'] })} disabled={!!row}>
              <SelectTrigger><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="stdio">stdio（本地进程）</SelectItem>
                <SelectItem value="sse">SSE（HTTP）</SelectItem>
                <SelectItem value="streamable_http">Streamable HTTP</SelectItem>
              </SelectContent>
            </Select>
          </label>
        </div>
        <label className={LABEL}>
          描述
          <Input value={form.description} onChange={(e) => set({ description: e.target.value })} placeholder="一句话说明用途（出现在连接列表）" />
        </label>
        {stdio ? (
          <>
            <label className={LABEL}>
              命令
              <Input value={form.command} onChange={(e) => set({ command: e.target.value })} placeholder="如 uvx mcp-server-mysql" className="font-mono text-[13px]" />
            </label>
            <div className="flex gap-3.5">
              <label className={cn(LABEL, 'flex-1')}>
                参数（每行一个）
                <Textarea rows={2} value={form.argsText} onChange={(e) => set({ argsText: e.target.value })} placeholder={'--read-only\n--dsn=…'} className="font-mono text-[13px]" />
              </label>
              <label className={cn(LABEL, 'flex-1')}>
                工作目录
                <Input value={form.cwd} onChange={(e) => set({ cwd: e.target.value })} placeholder="/data/workspace" className="font-mono text-[13px]" />
              </label>
            </div>
            <label className={LABEL}>
              环境变量（JSON）
              <Textarea rows={2} value={form.envText} onChange={(e) => set({ envText: e.target.value })} placeholder={'{"MYSQL_DSN":"mysql://…"}'} className="font-mono text-[13px]" />
            </label>
          </>
        ) : (
          <>
            <label className={LABEL}>
              URL
              <Input value={form.url} onChange={(e) => set({ url: e.target.value })} placeholder="https://example.com/mcp" className="font-mono text-[13px]" />
            </label>
            <label className={LABEL}>
              请求头（JSON）
              <Textarea rows={2} value={form.headersText} onChange={(e) => set({ headersText: e.target.value })} placeholder={'{"Authorization":"Bearer …"}'} className="font-mono text-[13px]" />
            </label>
          </>
        )}
        <div className="flex gap-3.5">
          <label className={cn(LABEL, 'w-40')}>
            超时（秒）
            <Input type="number" min={1} value={form.timeout} onChange={(e) => set({ timeout: Number(e.target.value) || 30 })} />
          </label>
          <div className="flex flex-1 items-end gap-2 pb-1.5">
            <Switch checked={form.enabled} onCheckedChange={(v) => set({ enabled: v === true })} id="mcp-enabled" />
            <label htmlFor="mcp-enabled" className="text-sm text-muted-foreground">启用（agent 加载其工具）</label>
          </div>
        </div>
        {error && <p role="alert" className="m-0 rounded-md bg-danger-soft px-3 py-2 text-sm text-destructive">{error}</p>}
      </div>
      <ModalActions>
        <Button variant="outline" onClick={onClose}>取消</Button>
        <Button onClick={() => void save()} disabled={busy || !form.serverName.trim()}>{row ? '保存' : '创建'}</Button>
      </ModalActions>
    </Modal>
  )
}

function McpPage() {
  const list = useJson<unknown>('/api/v1/mcp')
  const status = useJson<{ is_admin?: boolean }>('/api/auth/status')
  const rows = useMemo(() => mcpRows(list.data ?? []), [list.data])
  // Optimistic until both probes land: status wins, the payload's own shape is the fallback.
  const admin = status.data ? status.data.is_admin === true : rows.length ? rows[0].admin : true
  const [query, setQuery] = useState('')
  const [view, setView] = useState<'all' | 'on' | 'off'>('all')
  const [editing, setEditing] = useState<McpRow | null>(null)
  const [creating, setCreating] = useState(false)
  const [confirm, setConfirm] = useState<{ title: string; text: string; action: string; run(): Promise<unknown>; done: string } | null>(null)
  const [busyId, setBusyId] = useState<number | null>(null)
  const refresh = () => list.reload()

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return rows.filter((r) => {
      if (view === 'on' && !r.enabled) return false
      if (view === 'off' && r.enabled) return false
      return !q || r.serverName.toLowerCase().includes(q) || r.description.toLowerCase().includes(q)
    })
  }, [rows, query, view])

  const toggle = async (row: McpRow, enabled: boolean) => {
    setBusyId(row.id)
    try {
      // 终审 Critical：启停只发 { enabled }（McpConnectionUpdate extra=forbid，全量字段会 422）
      await fetchJson(`/api/v1/mcp/${row.id}`, { method: 'PUT', body: { enabled } })
      notify(enabled ? `已启用 ${row.serverName}` : `已停用 ${row.serverName}`, { type: 'success' })
      refresh()
    } catch (e) {
      void notify(message(e), { type: 'error' })
    } finally {
      setBusyId(null)
    }
  }
  const remove = (row: McpRow) =>
    setConfirm({ title: `删除连接 ${row.serverName}？`, text: '删除后 agent 不再加载其工具；该操作不可撤销。', action: '删除', done: '连接已删除', run: () => fetchJson(`/api/v1/mcp/${row.id}`, { method: 'DELETE' }) })

  const skeleton = list.data === null && !list.error
  const counts = `${rows.length} 个连接 · ${rows.filter((r) => r.enabled).length} 个已启用`
  const seg = (id: typeof view, label: string) => (
    <button type="button" aria-pressed={view === id} onClick={() => setView(id)}
      className={cn('h-[30px] rounded-md px-3 text-[13px]', view === id ? 'bg-accent-soft font-medium text-foreground' : 'text-muted-foreground hover:text-foreground')}>{label}</button>
  )

  let body: ReactNode
  if (skeleton) {
    body = (
      <div className="aiui-card-grid px-7 pb-6">
        {Array.from({ length: 3 }, (_, i) => <Skeleton key={i} className="h-44 rounded-2xl" />)}
      </div>
    )
  } else if (list.error && !list.data) {
    body = <StateBlock alert icon={<CircleAlert />} title="连接列表加载失败" line={list.error} action={<Button size="sm" variant="outline" onClick={refresh}>重试</Button>} />
  } else if (filtered.length === 0) {
    body = rows.length === 0
      ? <StateBlock icon={<Plug />} title="还没有 MCP 连接" line={admin ? '新建连接后，agent 即可在对话中调用其工具。' : 'MCP 连接由管理员统一配置；配置后你可以在对话中使用已启用的连接。'} action={admin ? <Button size="sm" onClick={() => setCreating(true)}><Plus aria-hidden />新建连接</Button> : undefined} />
      : <StateBlock icon={<Plug />} title="没有匹配的连接" line="换个关键词或切换筛选试试。" action={<Button size="sm" variant="outline" onClick={() => { setQuery(''); setView('all') }}>清除筛选</Button>} />
  } else {
    body = (
      <div className="aiui-card-grid px-7 pb-6">
        {filtered.map((r) => <McpCard key={r.id} row={r} admin={admin} busy={busyId === r.id} onToggle={(row, enabled) => void toggle(row, enabled)} onEdit={setEditing} onDelete={remove} />)}
        {admin ? (
          <button type="button" onClick={() => setCreating(true)}
            className="grid min-h-36 place-items-center rounded-2xl border border-dashed border-input text-sm text-muted-foreground hover:text-foreground">
            ＋ 新建连接
          </button>
        ) : null}
      </div>
    )
  }

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col" data-aiui-app-page="mcp">
      <div className="flex items-end gap-4 px-7 pb-4 pt-5">
        <h1 className="m-0 text-xl font-semibold leading-tight tracking-[-0.01em]">MCP 连接</h1>
        <span className="pb-0.5 text-[13px] text-muted-foreground">admin 托管的共享资源 · 所有用户对话可用</span>
        <span className="flex-1" />
        {admin ? <Button onClick={() => setCreating(true)}><Plus aria-hidden />新建连接</Button> : null}
      </div>
      <div className="flex items-center gap-2.5 px-7 pb-4">
        <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="搜索连接…" className="w-60" />
        <div className="flex items-center gap-1" role="group" aria-label="按状态筛选">
          {seg('all', '全部')}{seg('on', '已启用')}{seg('off', '已停用')}
        </div>
        <span className="ml-auto text-[13px] text-muted-foreground">{counts}</span>
      </div>
      {!admin && !skeleton ? (
        <p className="mx-7 mb-3 mt-0 rounded-md bg-muted px-3 py-2 text-sm text-muted-foreground">MCP 连接由管理员统一配置；你可以在对话中使用已启用的连接。</p>
      ) : null}
      {body}
      {creating || editing ? <McpDialog row={editing} onClose={() => { setCreating(false); setEditing(null) }} onSaved={() => { setCreating(false); setEditing(null); refresh(); void notify(editing ? '连接已保存' : '连接已创建', { type: 'success' }) }} /> : null}
      <Modal open={!!confirm} onOpenChange={(o) => !o && setConfirm(null)} title={confirm?.title ?? ''} description={confirm?.text}>
        <ModalActions>
          <Button variant="outline" onClick={() => setConfirm(null)}>取消</Button>
          <Button variant="destructive" onClick={() => { if (confirm) { const c = confirm; setConfirm(null); void c.run().then(() => { refresh(); void notify(c.done, { type: 'success' }) }) } }}>{confirm?.action}</Button>
        </ModalActions>
      </Modal>
    </div>
  )
}

export default McpPage

