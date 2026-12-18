/**
 * Skills (ragbase P3, design §5.2 + §7.0): the app shell's page for `skills`
 * — direction B's card gallery like the MCP page: pagebar title row, filter
 * bar, card grid (monogram tile, name, enable switch, description, content
 * size) and the create/edit form in a Modal (name/description/content with a
 * live character counter against the 32k cap).
 *
 * The agent loads enabled skills on demand (load_skill tool); the enable
 * switch updates the agent's skill list immediately (backend injects the
 * list per turn). Theme-follow contract: no colours hardcoded — tokens only.
 */
import { useMemo, useState, type ReactNode } from 'react'
import { CircleAlert, MoreHorizontal, PenLine, Plus, Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import { cn } from '@/lib/utils'
import { notify } from '@/sdk/notify'
import { fetchJson } from '@/sdk/services'
import { ago, useJson } from '../shared'
import { Pill } from '../ui'
import { Modal, ModalActions } from '../Modal'
import { skillRows, type SkillRow } from './model'

const CONTENT_CAP = 32_000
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

interface SkillForm {
  name: string
  description: string
  content: string
  enabled: boolean
}

const emptyForm = (): SkillForm => ({ name: '', description: '', content: '', enabled: true })

const overCap = (content: string) => [...content].length > CONTENT_CAP

/** One skill card. The switch is live: it PATCHes enabled and the agent list follows. */
function SkillCard({ row, onToggle, onEdit, onDelete, busy }: {
  row: SkillRow
  onToggle(row: SkillRow, enabled: boolean): void
  onEdit(row: SkillRow): void
  onDelete(row: SkillRow): void
  busy: boolean
}) {
  const off = !row.enabled
  const mono = row.name.replace(/[^A-Za-z0-9]/g, '').slice(0, 2).toUpperCase()
  const tileText = mono || row.name.slice(0, 1)
  return (
    <div className={cn(
      'flex flex-col gap-3 rounded-2xl border border-hairline bg-card px-5 py-4 shadow-xs transition-shadow hover:shadow-md',
      off && 'bg-muted/60',
    )}>
      <div className="flex items-center gap-3">
        <span aria-hidden className={cn('flex size-9 shrink-0 items-center justify-center rounded-full text-sm font-semibold', off ? 'bg-muted text-muted-foreground' : 'bg-accent-soft text-foreground')}>{tileText}</span>
        <span className={cn('min-w-0 flex-1 truncate text-[15px] font-semibold tracking-[-0.01em]', off && 'text-muted-foreground')}>{row.name}</span>
        <Switch checked={row.enabled} disabled={busy} onCheckedChange={(v) => onToggle(row, v)} aria-label={`${row.enabled ? '停用' : '启用'} ${row.name}`} />
      </div>
      <p className="m-0 line-clamp-2 min-h-[2.9em] text-sm leading-normal text-muted-foreground">{row.description || '—'}</p>
      <div className="mt-auto flex items-center gap-2 border-t border-hairline pt-3">
        <span className="font-mono text-xs text-muted-foreground">{row.contentChars.toLocaleString()} 字</span>
        <span className="text-xs text-muted-foreground">更新于 {ago(row.updatedMs)}</span>
        <span className="flex-1" />
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="icon-sm" aria-label={`${row.name} 的操作`}><MoreHorizontal /></Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={() => onEdit(row)}><PenLine />编辑…</DropdownMenuItem>
            <DropdownMenuItem variant="destructive" onSelect={() => onDelete(row)}><Trash2 />删除…</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
        {row.enabled ? <Pill tone="ok">已启用</Pill> : <Pill tone="idle">已停用</Pill>}
      </div>
    </div>
  )
}

/** Create/edit dialog with the live character counter against the 32k cap. */
function SkillDialog({ row, onClose, onSaved }: { row: SkillRow | null; onClose(): void; onSaved(): void }) {
  const [form, setForm] = useState<SkillForm>(() => row
    ? { name: row.name, description: row.description, content: row.content, enabled: row.enabled }
    : emptyForm())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const set = (patch: Partial<SkillForm>) => setForm((f) => ({ ...f, ...patch }))
  const chars = [...form.content].length
  const over = overCap(form.content)

  const save = async () => {
    if (!form.name.trim()) { setError('请填写技能名称。'); return }
    if (over) { setError(`正文超过上限（${CONTENT_CAP.toLocaleString()} 字符）。`); return }
    setBusy(true)
    setError(null)
    try {
      const body = { name: form.name.trim(), description: form.description.trim(), content: form.content, enabled: form.enabled }
      await (row ? fetchJson(`/api/v1/skills/${row.id}`, { method: 'PUT', body }) : fetchJson('/api/v1/skills', { body }))
      onSaved()
    } catch (e) {
      setError(message(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal open onOpenChange={(o) => !o && onClose()} title={row ? `编辑技能 ${row.name}` : '新建技能'}
      description="描述出现在 agent 的技能清单里；正文在任务匹配时由 agent 经 load_skill 加载。">
      <div className="flex flex-col gap-3.5">
        <div className="flex gap-3.5">
          <label className="flex flex-1 flex-col gap-1.5 text-sm font-medium text-foreground">
            名称
            <Input value={form.name} onChange={(e) => set({ name: e.target.value })} placeholder="如 部署排障手册" />
          </label>
          <div className="flex w-56 flex-col gap-1.5 text-sm font-medium text-foreground">
            启用
            <div className="flex items-center gap-2 pb-1.5">
              <Switch checked={form.enabled} onCheckedChange={(v) => set({ enabled: v === true })} id="skill-enabled" />
              <label htmlFor="skill-enabled" className="text-sm font-normal text-muted-foreground">启用后 agent 清单即更新</label>
            </div>
          </div>
        </div>
        <label className="flex flex-col gap-1.5 text-sm font-medium text-foreground">
          描述（清单里的一句话介绍）
          <Input value={form.description} onChange={(e) => set({ description: e.target.value })} placeholder="部署失败时的标准排查顺序与修复动作" />
        </label>
        <label className="flex flex-col gap-1.5 text-sm font-medium text-foreground">
          正文（markdown）
          <Textarea rows={12} value={form.content} onChange={(e) => set({ content: e.target.value })}
            placeholder={'## 排查顺序\n1. 服务端口与进程状态\n2. …'}
            className={cn('font-mono text-[13px] leading-relaxed', over && 'border-destructive')} />
          <span className={cn('text-right text-xs', over ? 'text-destructive' : 'text-muted-foreground')}>
            {chars.toLocaleString()} / {CONTENT_CAP.toLocaleString()} 字符
          </span>
        </label>
        {error && <p role="alert" className="m-0 rounded-md bg-danger-soft px-3 py-2 text-sm text-destructive">{error}</p>}
      </div>
      <ModalActions>
        <Button variant="outline" onClick={onClose}>取消</Button>
        <Button onClick={() => void save()} disabled={busy || !form.name.trim() || over}>{row ? '保存' : '创建'}</Button>
      </ModalActions>
    </Modal>
  )
}

function SkillsPage() {
  const list = useJson<unknown>('/api/v1/skills')
  const rows = useMemo(() => skillRows(list.data ?? []), [list.data])
  const [query, setQuery] = useState('')
  const [view, setView] = useState<'all' | 'on' | 'off'>('all')
  const [editing, setEditing] = useState<SkillRow | null>(null)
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

  const toggle = async (row: SkillRow, enabled: boolean) => {
    setBusyId(row.id)
    try {
      await fetchJson(`/api/v1/skills/${row.id}/enabled`, { method: 'PATCH', body: { enabled } })
      notify(enabled ? `已启用 ${row.name}` : `已停用 ${row.name}`, { type: 'success' })
      refresh()
    } catch (e) {
      void notify(message(e), { type: 'error' })
    } finally {
      setBusyId(null)
    }
  }
  const remove = (row: SkillRow) =>
    setConfirm({ title: `删除技能 ${row.name}？`, text: '删除后 agent 不再加载该技能；该操作不可撤销。', action: '删除', done: '技能已删除', run: () => fetchJson(`/api/v1/skills/${row.id}`, { method: 'DELETE' }) })

  const skeleton = list.data === null && !list.error
  const counts = `${rows.length} 个技能 · ${rows.filter((r) => r.enabled).length} 个已启用`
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
    body = <StateBlock alert icon={<CircleAlert />} title="技能列表加载失败" line={list.error} action={<Button size="sm" variant="outline" onClick={refresh}>重试</Button>} />
  } else if (filtered.length === 0) {
    body = rows.length === 0
      ? <StateBlock icon={<PenLine />} title="创建你的第一个技能" line="技能是一类任务的标准做法：创建后 agent 在对话中按需加载执行。" action={<Button size="sm" onClick={() => setCreating(true)}><Plus aria-hidden />新建技能</Button>} />
      : <StateBlock icon={<PenLine />} title="没有匹配的技能" line="换个关键词或切换筛选试试。" action={<Button size="sm" variant="outline" onClick={() => { setQuery(''); setView('all') }}>清除筛选</Button>} />
  } else {
    body = (
      <div className="aiui-card-grid px-7 pb-6">
        {filtered.map((r) => <SkillCard key={r.id} row={r} busy={busyId === r.id} onToggle={(row, enabled) => void toggle(row, enabled)} onEdit={setEditing} onDelete={remove} />)}
        <button type="button" onClick={() => setCreating(true)}
          className="grid min-h-36 place-items-center rounded-2xl border border-dashed border-input text-sm text-muted-foreground hover:text-foreground">
          ＋ 新建技能
        </button>
      </div>
    )
  }

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col" data-aiui-app-page="skills">
      <div className="flex items-end gap-4 px-7 pb-4 pt-5">
        <h1 className="m-0 text-xl font-semibold leading-tight tracking-[-0.01em]">技能</h1>
        <span className="pb-0.5 text-[13px] text-muted-foreground">教 agent 掌握一类任务的做法 · 对话中按需加载</span>
        <span className="flex-1" />
        <Button onClick={() => setCreating(true)}><Plus aria-hidden />新建技能</Button>
      </div>
      <div className="flex items-center gap-2.5 px-7 pb-4">
        <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="搜索技能…" className="w-60" />
        <div className="flex items-center gap-1" role="group" aria-label="按状态筛选">
          {seg('all', '全部')}{seg('on', '已启用')}{seg('off', '已停用')}
        </div>
        <span className="ml-auto text-[13px] text-muted-foreground">{counts}</span>
      </div>
      {body}
      {creating || editing ? <SkillDialog row={editing} onClose={() => { setCreating(false); setEditing(null) }} onSaved={() => { setCreating(false); setEditing(null); refresh(); void notify(editing ? '技能已保存' : '技能已创建', { type: 'success' }) }} /> : null}
      <Modal open={!!confirm} onOpenChange={(o) => !o && setConfirm(null)} title={confirm?.title ?? ''} description={confirm?.text}>
        <ModalActions>
          <Button variant="outline" onClick={() => setConfirm(null)}>取消</Button>
          <Button variant="destructive" onClick={() => { if (confirm) { const c = confirm; setConfirm(null); void c.run().then(() => { refresh(); void notify(c.done, { type: 'success' }) }) } }}>{confirm?.action}</Button>
        </ModalActions>
      </Modal>
    </div>
  )
}

export default SkillsPage
