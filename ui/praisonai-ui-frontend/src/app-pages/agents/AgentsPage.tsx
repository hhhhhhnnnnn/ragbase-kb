/**
 * Agents (ragbase P4, design 2026-12-17): the app shell's page for `agents` —
 * direction B's card gallery (pagebar title row, filter bar, card grid) with
 * the edit form in a Modal. Custom agents compose KB / skills / MCP
 * connections with a persona prompt; the card's 「开始对话」 deep-links to
 * /chat?agent=<name> where the chat page renders the agent's identity.
 *
 * Write access follows the backend: own rows for everyone, shared-pool rows
 * (userId 0) only for admin. Theme-follow contract: no colours hardcoded —
 * every surface goes through the shell tokens (design §7.0).
 */
import { useMemo, useState, type ReactNode } from 'react'
import { Bot, CircleAlert, MessageCircle, MoreHorizontal, PenLine, Plus, Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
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
import { agentRows, clearInertFields, emptyForm, formComplete, monogram, rowToForm, summaryOf, toCreateBody, toUpdateBody, type AgentForm, type AgentMode, type AgentRow } from './model'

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

function CardTile({ name, off }: { name: string; off?: boolean }) {
  return (
    <span aria-hidden className={cn('flex size-9 shrink-0 items-center justify-center rounded-full text-sm font-semibold', off ? 'bg-muted text-muted-foreground' : 'bg-accent-soft text-foreground')}>
      {monogram(name)}
    </span>
  )
}

const modeLabel = (mode: AgentMode) => (mode === 'rag' ? '知识库问答' : '工具智能体')

/** One agent card. Writable rows get the live switch and the edit/delete menu. */
function AgentCard({ row, writable, onToggle, onEdit, onDelete, onChat, busy }: {
  row: AgentRow
  writable: boolean
  onToggle(row: AgentRow, enabled: boolean): void
  onEdit(row: AgentRow): void
  onDelete(row: AgentRow): void
  onChat(row: AgentRow): void
  busy: boolean
}) {
  const off = !row.enabled
  return (
    <div className={cn(
      'flex flex-col gap-3 rounded-2xl border border-hairline bg-card px-5 py-4 shadow-xs transition-shadow hover:shadow-md',
      off && 'bg-muted/60',
    )}>
      <div className="flex items-center gap-3">
        <CardTile name={row.name} off={off} />
        <span className={cn('min-w-0 flex-1 truncate text-[15px] font-semibold tracking-[-0.01em]', off && 'text-muted-foreground')}>{row.name}</span>
        {writable ? <Switch checked={row.enabled} disabled={busy} onCheckedChange={(v) => onToggle(row, v)} aria-label={`${row.enabled ? '停用' : '启用'} ${row.name}`} /> : null}
      </div>
      <p className="m-0 line-clamp-2 min-h-[2.9em] text-sm leading-normal text-muted-foreground">{summaryOf(row) || '—'}</p>
      <div className="mt-auto flex flex-col gap-2 border-t border-hairline pt-3">
        <div className="flex items-center gap-2">
          <Pill tone="info">{modeLabel(row.mode)}</Pill>
          <Pill tone={row.userId === 0 ? 'info' : 'idle'}>{row.userId === 0 ? '共享' : '个人'}</Pill>
          <span className="flex-1" />
          {writable ? (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" size="icon-sm" aria-label={`${row.name} 的操作`}><MoreHorizontal /></Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onSelect={() => onEdit(row)}><PenLine />编辑…</DropdownMenuItem>
                <DropdownMenuItem variant="destructive" onSelect={() => onDelete(row)}><Trash2 />删除…</DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          ) : null}
          {row.enabled ? <Pill tone="ok">已启用</Pill> : <Pill tone="idle">已停用</Pill>}
        </div>
        <div className="flex items-center gap-2">
          <span className="min-w-0 flex-1 truncate text-xs text-muted-foreground">
            {row.mode === 'rag'
              ? (row.kbName ? `库 · ${row.kbName}` : '库 · 全库融合')
              : `技能 ${row.skillNames.length} · MCP ${row.mcpIds === null ? '全部' : row.mcpIds.length}`}
          </span>
          {row.enabled ? (
            <Button size="sm" variant="outline" onClick={() => onChat(row)}>
              <MessageCircle aria-hidden />开始对话
            </Button>
          ) : null}
        </div>
      </div>
    </div>
  )
}

const LABEL = 'flex flex-col gap-1.5 text-sm font-medium text-foreground'

interface MultiOpt { id: number; label: string }

/** Checkbox multi-select list（技能 / MCP 连接共用）。 */
function CheckList({ options, checked, onToggle, empty }: {
  options: MultiOpt[]
  checked(id: number): boolean
  onToggle(id: number): void
  empty: string
}) {
  if (options.length === 0) return <p className="m-0 rounded-md bg-muted px-3 py-2 text-sm text-muted-foreground">{empty}</p>
  return (
    <div className="grid max-h-40 grid-cols-1 gap-1 overflow-y-auto rounded-md border border-hairline p-2">
      {options.map((o) => (
        <label key={o.id} className="flex items-center gap-2 rounded px-1 py-0.5 text-sm text-foreground hover:bg-muted">
          <Checkbox checked={checked(o.id)} onCheckedChange={() => onToggle(o.id)} />
          <span className="min-w-0 truncate">{o.label}</span>
        </label>
      ))}
    </div>
  )
}

/** Create/edit dialog: mode-conditional fields (the other branch stays hidden & cleared). */
function AgentDialog({ row, onClose, onSaved }: { row: AgentRow | null; onClose(): void; onSaved(): void }) {
  const [form, setForm] = useState<AgentForm>(() => (row ? rowToForm(row) : emptyForm()))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const kbs = useJson<{ items?: unknown[] } | unknown[]>('/api/v1/kb')
  const skills = useJson<unknown>('/api/v1/skills')
  const mcps = useJson<unknown>('/api/v1/mcp')
  const set = (patch: Partial<AgentForm>) => setForm((f) => ({ ...f, ...patch }))

  const kbOptions: MultiOpt[] = useMemo(() => {
    const list = Array.isArray(kbs.data) ? kbs.data : Array.isArray(kbs.data?.items) ? kbs.data.items : []
    return list.map((raw) => {
      const p = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>
      return { id: typeof p.id === 'number' ? p.id : 0, label: typeof p.name === 'string' ? p.name : '' }
    }).filter((o) => o.id && o.label)
  }, [kbs.data])
  const skillOptions: MultiOpt[] = useMemo(() => {
    const list = Array.isArray(skills.data) ? skills.data : []
    return list.map((raw) => {
      const p = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>
      return { id: typeof p.id === 'number' ? p.id : 0, label: typeof p.name === 'string' ? p.name : '' }
    }).filter((o) => o.id && o.label)
  }, [skills.data])
  const mcpOptions: MultiOpt[] = useMemo(() => {
    const list = Array.isArray(mcps.data) ? mcps.data : []
    return list.map((raw) => {
      const p = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>
      return { id: typeof p.id === 'number' ? p.id : 0, label: typeof p.server_name === 'string' ? p.server_name : '' }
    }).filter((o) => o.id && o.label)
  }, [mcps.data])

  const agent = form.mode === 'agent'
  const complete = formComplete(form)

  const setMode = (mode: AgentMode) => set(clearInertFields(form, mode))
  const toggleSkill = (id: number) =>
    set({ skillIds: form.skillIds.includes(id) ? form.skillIds.filter((x) => x !== id) : [...form.skillIds, id] })
  const toggleMcp = (id: number) => {
    // null = 全选态：首次改动展开为显式列表（语义不变，之后逐个增删）
    const cur = form.mcpIds === null ? mcpOptions.map((o) => o.id) : form.mcpIds
    set({ mcpIds: cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id] })
  }
  const mcpChecked = (id: number) => (form.mcpIds === null ? true : form.mcpIds.includes(id))

  const save = async () => {
    if (!complete) { setError('请补全字段：名称必填（中英文/数字/下划线/连字符，禁空格）。'); return }
    setBusy(true)
    setError(null)
    try {
      // 模式条件字段：另一分支已在 clearInertFields 清空，这里按当前模式全量提交
      await (row
        ? fetchJson(`/api/v1/agents/${row.id}`, { method: 'PUT', body: toUpdateBody(form) })
        : fetchJson('/api/v1/agents', { body: toCreateBody(form) }))
      onSaved()
    } catch (e) {
      setError(message(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal open onOpenChange={(o) => !o && onClose()} title={row ? `编辑智能体 ${row.name}` : '新建智能体'} description="组合知识库、技能与 MCP 连接，配上人设提示词，就是一个可对话的角色。">
      <div className="flex flex-col gap-3.5">
        <div className="flex gap-3.5">
          <label className={cn(LABEL, 'flex-1')}>
            名称
            <Input value={form.name} onChange={(e) => set({ name: e.target.value })} placeholder="如 财务助手（禁空格，≤64）" />
          </label>
          <label className={cn(LABEL, 'w-52')}>
            模式
            <Select value={form.mode} onValueChange={(v) => setMode(v as AgentMode)}>
              <SelectTrigger><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="agent">工具智能体（技能 + MCP）</SelectItem>
                <SelectItem value="rag">知识库问答（引用来源）</SelectItem>
              </SelectContent>
            </Select>
          </label>
        </div>
        <label className={LABEL}>
          描述
          <Input value={form.description} onChange={(e) => set({ description: e.target.value })} placeholder="一句话说明角色（出现在卡片与欢迎白）" />
        </label>
        <label className={LABEL}>
          人设提示词
          <Textarea rows={4} value={form.systemPrompt} onChange={(e) => set({ systemPrompt: e.target.value })} placeholder={'如：你是叙事领域的专家，回答时先给故事梗概再展开细节…'} />
          <span className="text-xs text-muted-foreground">会拼接在通用工具纪律之前；留空 = 纯通用行为（≤8000 字）。</span>
        </label>
        {form.mode === 'rag' ? (
          <label className={LABEL}>
            绑定知识库（新会话的初始检索范围；可留空 = 全库融合，会话内可改）
            <Select value={form.kbId} onValueChange={(v) => set({ kbId: v === '__none__' ? '' : v })}>
              <SelectTrigger><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="__none__">全库融合（不绑定）</SelectItem>
                {kbOptions.map((o) => <SelectItem key={o.id} value={String(o.id)}>{o.label}</SelectItem>)}
              </SelectContent>
            </Select>
          </label>
        ) : (
          <>
            <div className={LABEL}>
              技能（勾选后 agent 按需加载全文；不勾 = 不注入）
              <CheckList options={skillOptions} checked={(id) => form.skillIds.includes(id)} onToggle={toggleSkill} empty="还没有技能——先去技能页创建。" />
            </div>
            <div className={LABEL}>
              MCP 连接（勾选连接的全部工具；默认全选 = 全部连接）
              <CheckList options={mcpOptions} checked={mcpChecked} onToggle={toggleMcp} empty="还没有 MCP 连接——管理员可在 MCP 页配置。" />
            </div>
          </>
        )}
        <div className="flex items-center gap-2">
          <Switch checked={form.enabled} onCheckedChange={(v) => set({ enabled: v === true })} id="agent-enabled" />
          <label htmlFor="agent-enabled" className="text-sm text-muted-foreground">启用（可从卡片开始对话）</label>
        </div>
        {error && <p role="alert" className="m-0 rounded-md bg-danger-soft px-3 py-2 text-sm text-destructive">{error}</p>}
      </div>
      <ModalActions>
        <Button variant="outline" onClick={onClose}>取消</Button>
        <Button onClick={() => void save()} disabled={busy || !form.name.trim()}>{row ? '保存' : '创建'}</Button>
      </ModalActions>
    </Modal>
  )
}

function AgentsPage() {
  const list = useJson<unknown>('/api/v1/agents')
  const status = useJson<{ is_admin?: boolean }>('/api/auth/status')
  const rows = useMemo(() => agentRows(list.data ?? []), [list.data])
  const admin = status.data ? status.data.is_admin === true : rows.length ? rows[0].userId !== 0 : true
  const [query, setQuery] = useState('')
  const [view, setView] = useState<'all' | 'on' | 'off'>('all')
  const [editing, setEditing] = useState<AgentRow | null>(null)
  const [creating, setCreating] = useState(false)
  const [confirm, setConfirm] = useState<{ title: string; text: string; action: string; run(): Promise<unknown>; done: string } | null>(null)
  const [busyId, setBusyId] = useState<number | null>(null)
  const refresh = () => list.reload()

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return rows.filter((r) => {
      if (view === 'on' && !r.enabled) return false
      if (view === 'off' && r.enabled) return false
      return !q || r.name.toLowerCase().includes(q) || r.description.toLowerCase().includes(q)
    })
  }, [rows, query, view])

  // 写权限同源后端：own 行人人可写；共享池行（userId 0）仅 admin
  const writable = (row: AgentRow) => (admin ? true : row.userId !== 0)

  const toggle = async (row: AgentRow, enabled: boolean) => {
    setBusyId(row.id)
    try {
      await fetchJson(`/api/v1/agents/${row.id}`, { method: 'PUT', body: { enabled } })
      notify(enabled ? `已启用 ${row.name}` : `已停用 ${row.name}`, { type: 'success' })
      refresh()
    } catch (e) {
      void notify(message(e), { type: 'error' })
    } finally {
      setBusyId(null)
    }
  }
  const remove = (row: AgentRow) =>
    setConfirm({ title: `删除智能体 ${row.name}？`, text: '删除后其会话回落通用对话；该操作不可撤销。', action: '删除', done: '智能体已删除', run: () => fetchJson(`/api/v1/agents/${row.id}`, { method: 'DELETE' }) })
  const chat = (row: AgentRow) => {
    window.location.href = `/chat?agent=${encodeURIComponent(row.name)}`
  }

  const skeleton = list.data === null && !list.error
  const counts = `${rows.length} 个智能体 · ${rows.filter((r) => r.enabled).length} 个已启用`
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
    body = <StateBlock alert icon={<CircleAlert />} title="智能体列表加载失败" line={list.error} action={<Button size="sm" variant="outline" onClick={refresh}>重试</Button>} />
  } else if (filtered.length === 0) {
    body = rows.length === 0
      ? <StateBlock icon={<Bot />} title="创建你的第一个智能体" line="组合知识库、技能与 MCP 连接，配上人设提示词，就是一个可对话的角色。" action={<Button size="sm" onClick={() => setCreating(true)}><Plus aria-hidden />新建智能体</Button>} />
      : <StateBlock icon={<Bot />} title="没有匹配的智能体" line="换个关键词或切换筛选试试。" action={<Button size="sm" variant="outline" onClick={() => { setQuery(''); setView('all') }}>清除筛选</Button>} />
  } else {
    body = (
      <div className="aiui-card-grid px-7 pb-6">
        {filtered.map((r) => <AgentCard key={r.id} row={r} writable={writable(r)} busy={busyId === r.id} onToggle={(row, enabled) => void toggle(row, enabled)} onEdit={setEditing} onDelete={remove} onChat={chat} />)}
        <button type="button" onClick={() => setCreating(true)}
          className="grid min-h-36 place-items-center rounded-2xl border border-dashed border-input text-sm text-muted-foreground hover:text-foreground">
          ＋ 新建智能体
        </button>
      </div>
    )
  }

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col" data-aiui-app-page="agents">
      <div className="flex items-end gap-4 px-7 pb-4 pt-5">
        <h1 className="m-0 text-xl font-semibold leading-tight tracking-[-0.01em]">智能体</h1>
        <span className="pb-0.5 text-[13px] text-muted-foreground">自定义角色 · 知识库 + 技能 + MCP 的组合 · 从卡片进入对话</span>
        <span className="flex-1" />
        <Button onClick={() => setCreating(true)}><Plus aria-hidden />新建智能体</Button>
      </div>
      <div className="flex items-center gap-2.5 px-7 pb-4">
        <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="搜索智能体…" className="w-60" />
        <div className="flex items-center gap-1" role="group" aria-label="按状态筛选">
          {seg('all', '全部')}{seg('on', '已启用')}{seg('off', '已停用')}
        </div>
        <span className="ml-auto text-[13px] text-muted-foreground">{counts}</span>
      </div>
      {body}
      {creating || editing ? <AgentDialog row={editing} onClose={() => { setCreating(false); setEditing(null) }} onSaved={() => { setCreating(false); setEditing(null); refresh(); void notify(editing ? '智能体已保存' : '智能体已创建', { type: 'success' }) }} /> : null}
      <Modal open={!!confirm} onOpenChange={(o) => !o && setConfirm(null)} title={confirm?.title ?? ''} description={confirm?.text}>
        <ModalActions>
          <Button variant="outline" onClick={() => setConfirm(null)}>取消</Button>
          <Button variant="destructive" onClick={() => { if (confirm) { const c = confirm; setConfirm(null); void c.run().then(() => { refresh(); void notify(c.done, { type: 'success' }) }) } }}>{confirm?.action}</Button>
        </ModalActions>
      </Modal>
    </div>
  )
}

export default AgentsPage
