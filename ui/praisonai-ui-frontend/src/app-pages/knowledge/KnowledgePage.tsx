/**
 * Knowledge (ragbase rework, frontend-kb-users-pages): the app shell's page
 * for `knowledge`, now two-level — the list of the user's knowledge bases
 * (GET /api/v1/kb), and inside one, its documents (GET /api/v1/kb/{name}/files)
 * with upload, per-file reingest and delete, and the kb's own description/
 * rebuild/delete behind More. Upstream's flat single-store page is gone:
 * ragbase is multi-kb, per-user (design §4.2). The in-kb search box lands in
 * Task 9. Copy is Chinese (matches the ragbase manifest), requests all go to
 * /api/v1/kb*; the old /api/knowledge* and attachment links are removed.
 */
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { BookOpen, ChevronLeft, CircleAlert, FileText, MoreHorizontal, Plus, SearchX, Trash, Upload } from 'lucide-react'
import { ListDetail, ListPagination, type ListColumn, type ListSort } from '@/components/page/ListDetail'
import { Facts, TemplateSearch } from '@/components/page/parts'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Input } from '@/components/ui/input'
import { Progress } from '@/components/ui/progress'
import { Skeleton } from '@/components/ui/skeleton'
import { Spinner } from '@/components/ui/spinner'
import { cn } from '@/lib/utils'
import { notify } from '@/sdk/notify'
import { fetchJson } from '@/sdk/services'
import { ago, fullTime, useJson, useNow } from '../shared'
import { Pill } from '../ui'
import { Modal, ModalActions } from '../Modal'
import { fileType, fileRows, fileStatus, isStalePolling, kbRows, searchHits, shouldPoll, similarityPct, snippet, type FileRow, type Hit, type KbRow, type Segment } from './model'

const PAGE_SIZE = 20
const NARROW = '(max-width: 767px)'
const JOB_LABEL = { queued: '排队中', uploading: '上传中', done: '已提交，索引中', failed: '失败' } as const

interface Job { key: number; file: File; state: keyof typeof JOB_LABEL; error?: string }
interface Confirm { title: string; text: string; action: string; run(): Promise<unknown>; done: string }

const message = (e: unknown) => (e instanceof Error ? e.message : String(e))
const subscribeNarrow = (cb: () => void) => {
  const m = window.matchMedia(NARROW)
  m.addEventListener('change', cb)
  return () => m.removeEventListener('change', cb)
}
const useNarrow = () => useSyncExternalStore(subscribeNarrow, () => window.matchMedia(NARROW).matches, () => false)

/** An icon tile, a title and one line: the empty, no-match and error states. */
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

function Marked({ segments }: { segments: readonly Segment[] }) {
  return <>{segments.map((s, i) => (s.hit ? <mark key={i} className="rounded-xs bg-accent-soft text-foreground">{s.text}</mark> : <span key={i}>{s.text}</span>))}</>
}

/** ragbase: the bar shows 1/(1+distance) — visual only, the L2 distance itself is smaller-is-better. */
function Relevance({ pct }: { pct: number }) {
  return (
    <span className="inline-flex items-center gap-2" title={`相关度 ${pct}%`}>
      <span aria-hidden className="h-1.5 w-12 overflow-hidden rounded-full bg-muted"><span className="block h-full rounded-full bg-primary" style={{ width: `${pct}%` }} /></span>
      <span className="tabular-nums">{pct}%</span>
    </span>
  )
}

/** Files into one knowledge base, one at a time, each with its own state. */
function useUploads(kbName: string, onAdded: () => void) {
  const [jobs, setJobs] = useState<Job[]>([])
  const next = useRef(0)
  const add = useCallback((files: Iterable<File>) => setJobs((js) => [...js, ...[...files].map((file) => ({ key: next.current++, file, state: 'queued' as const }))]), [])
  const busy = jobs.some((j) => j.state === 'uploading')
  const queued = jobs.find((j) => j.state === 'queued')
  useEffect(() => {
    if (busy || !queued) return
    const set = (patch: Partial<Job>) => setJobs((js) => js.map((j) => (j.key === queued.key ? { ...j, ...patch } : j)))
    set({ state: 'uploading' })
    const body = new FormData()
    body.append('file', queued.file)
    fetchJson(`/api/v1/kb/${encodeURIComponent(kbName)}/files`, { method: 'POST', body }).then(
      () => {
        set({ state: 'done' })
        onAdded()
      },
      (e: unknown) => set({ state: 'failed', error: message(e) }),
    )
  }, [busy, queued, onAdded, kbName])
  return { jobs, add, clear: () => setJobs((js) => js.filter((j) => j.state === 'uploading' || j.state === 'queued')) }
}

function KnowledgePage() {
  // ragbase: two-level — the kb list, or one kb's documents.
  const [view, setView] = useState<{ mode: 'list' } | { mode: 'kb'; kb: KbRow }>({ mode: 'list' })
  const now = useNow()
  const narrow = useNarrow()
  const [confirm, setConfirm] = useState<Confirm | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const run = async (c: Confirm) => {
    setNotice(null)
    try {
      await c.run()
      void notify(c.done, { type: 'success' })
    } catch (e) {
      setNotice(`${c.action}失败：${message(e)}`)
    }
  }
  const open = (kb: KbRow) => { setNotice(null); setView({ mode: 'kb', kb }) }
  const back = () => setView({ mode: 'list' })

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col" data-aiui-app-page="knowledge" data-drill={narrow && view.mode === 'kb' ? '' : undefined}>
      {notice && <p role="alert" className="m-0 mt-3 rounded-md bg-danger-soft px-3 py-2 text-sm text-destructive">{notice}</p>}
      {view.mode === 'list'
        ? <KbList narrow={narrow} now={now} onNotice={setNotice} onOpen={open} />
        : <KbFiles key={view.kb.id} kb={view.kb} narrow={narrow} now={now} onNotice={setNotice} onBack={back} onConfirm={setConfirm} run={run} />}
      <Modal open={!!confirm} onOpenChange={(o) => !o && setConfirm(null)} title={confirm?.title ?? ''} description={confirm?.text}>
        <ModalActions>
          <Button variant="outline" onClick={() => setConfirm(null)}>取消</Button>
          <Button variant="destructive" onClick={() => { if (confirm) void run(confirm); setConfirm(null) }}>{confirm?.action}</Button>
        </ModalActions>
      </Modal>
    </div>
  )
}

const timeCell = (created: number, now: number) =>
  Number.isFinite(created) ? (
    <time className="whitespace-nowrap text-muted-foreground" dateTime={new Date(created).toISOString()} title={fullTime(created)}>{ago(created, now)}</time>
  ) : (
    <span className="text-tier-3">—</span>
  )

const skeletonColumns = (narrow: boolean, labels: string[]) =>
  labels.map((label, i) => ({ key: label.toLowerCase(), label, align: i > 0 && label !== '描述' ? ('end' as const) : undefined, render: () => <Skeleton className={cn('inline-block h-4 align-middle', i === 0 ? (narrow ? 'w-32' : 'w-40') : 'w-14')} /> }))

/** Level 1: the user's knowledge bases (GET /api/v1/kb). A row click opens the kb. */
function KbList({ narrow, now, onNotice, onOpen }: {
  narrow: boolean
  now: number
  onNotice(text: string | null): void
  onOpen(kb: KbRow): void
}) {
  const list = useJson<unknown>('/api/v1/kb')
  const rows = useMemo(() => kbRows(list.data), [list.data])
  const [creating, setCreating] = useState(false)
  const [sort, setSort] = useState<ListSort>({ key: 'created', dir: 'desc' })
  const [page, setPage] = useState(1)
  const skeleton = list.loading && !list.data
  const { reload } = list
  const refresh = useCallback(() => reload(), [reload])
  const toggleSort = (key: string) => setSort((s) => (s.key === key ? { key, dir: s.dir === 'asc' ? 'desc' : 'asc' } : { key, dir: key === 'name' || key === 'description' ? 'asc' : 'desc' }))

  const sorted = useMemo(() => [...rows].sort((a, b) => {
    const key = sort.key === 'name' ? (r: KbRow) => r.name.toLowerCase() : sort.key === 'description' ? (r: KbRow) => r.description.toLowerCase() : (r: KbRow) => (Number.isFinite(r.created) ? r.created : 0)
    const dir = sort.dir === 'asc' ? 1 : -1
    return key(a) < key(b) ? -dir : key(a) > key(b) ? dir : 0
  }), [rows, sort])
  const shown = sorted.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE)

  /** Level 1 row: the kb with a string id for ListDetail. */
type KbLRow = Omit<KbRow, 'id'> & { id: string }

const nameCell = (r: KbLRow) => (
    <span className="flex min-w-0 items-center gap-2.5">
      <span aria-hidden className="flex size-6 shrink-0 items-center justify-center rounded-sm bg-muted text-muted-foreground [&_svg]:size-3.5"><BookOpen /></span>
      <span className="flex min-w-0 flex-col">
        <span className={cn('block truncate font-medium text-foreground', narrow ? 'max-w-[12.5rem]' : 'max-w-[16rem]')}>{r.name}</span>
        {narrow && <span className="truncate text-xs font-normal text-tier-3">{`${r.description || '无描述'} · ${r.fileCount} 个文档`}</span>}
      </span>
    </span>
  )
  const wide = (cols: ListColumn<KbLRow>[]) => (narrow ? [] : cols)
  const columns: ListColumn<KbLRow>[] = skeleton
    ? skeletonColumns(narrow, narrow ? ['名称', '创建'] : ['名称', '描述', '文档数', '创建'])
    : [
        { key: 'name', label: '名称', render: nameCell },
        ...wide([{ key: 'description', label: '描述', render: (r: KbLRow) => <span className="block max-w-[24rem] truncate text-muted-foreground">{r.description || '—'}</span> }]),
        { key: 'files', label: '文档数', align: 'end', render: (r: KbLRow) => <span className="tabular-nums">{r.fileCount}</span> },
        { key: 'created', label: '创建', align: 'end', render: (r: KbLRow) => timeCell(r.created, now) },
      ]

  const outline = (label: string, onClick: () => void) => <Button size="sm" variant="outline" onClick={onClick}>{label}</Button>
  const empty = list.error && !list.data ? (
    <StateBlock alert icon={<CircleAlert />} title="知识库加载失败" line={list.error} action={outline('重试', refresh)} />
  ) : (
    <StateBlock icon={<BookOpen />} title="还没有知识库" line="新建一个知识库，上传文档后即可在对话中检索引用。" action={<Button size="sm" onClick={() => setCreating(true)}><Plus aria-hidden />新建知识库</Button>} />
  )

  return (
    <>
      <ListDetail<KbLRow>
        label="知识库"
        columns={columns}
        rows={skeleton
          ? Array.from({ length: 6 }, (_, i) => ({ id: `s-${i}`, name: '', description: '', embedModel: '', fileCount: 0, created: Number.NaN }))
          : shown.map((r) => ({ ...r, id: String(r.id) }))}
        onSelect={(id) => { const kb = id ? rows.find((r) => String(r.id) === id) : null; if (kb) onOpen(kb) }}
        {...(skeleton ? {} : { sort, onSort: toggleSort })}
        toolbar={
          <span className="flex items-center gap-1">
            <span className="flex-1" />
            <Button size="sm" onClick={() => setCreating(true)}><Plus aria-hidden />新建知识库</Button>
          </span>
        }
        empty={empty}
        footer={rows.length > PAGE_SIZE ? <ListPagination page={page} pageSize={PAGE_SIZE} total={rows.length} onPage={setPage} hints={!narrow} /> : undefined}
      />
      <CreateKbDialog open={creating} onClose={() => setCreating(false)} onNotice={onNotice} onCreated={(kb) => { setCreating(false); onOpen(kb); void notify('知识库已创建', { type: 'success' }) }} />
    </>
  )
}

function CreateKbDialog({ open, onClose, onNotice, onCreated }: { open: boolean; onClose(): void; onNotice(text: string | null): void; onCreated(kb: KbRow): void }) {
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const field = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (open) return
    setName('')
    setDescription('')
    setError(null)
  }, [open])

  const save = async () => {
    setBusy(true)
    setError(null)
    try {
      const kb = await fetchJson<{ id: number; name: string; description: string; embed_model: string; file_count: number; create_time: string }>('/api/v1/kb', { body: { name: name.trim(), description: description.trim() } })
      onCreated({ id: kb.id, name: kb.name, description: kb.description, embedModel: kb.embed_model, fileCount: kb.file_count ?? 0, created: Date.parse(kb.create_time) })
    } catch (e) {
      setError(message(e))
      onNotice(null)
    } finally {
      setBusy(false)
    }
  }
  const label = 'flex flex-col gap-1.5 text-sm font-medium text-foreground'
  return (
    <Modal open={open} onOpenChange={(o) => !o && onClose()} title="新建知识库" description="上传文档后，绑定此库的对话即可检索引用。" onOpenAutoFocus={(e) => { e.preventDefault(); field.current?.focus() }}>
      <form className="flex flex-col gap-4" onSubmit={(e) => { e.preventDefault(); if (name.trim() && !busy) void save() }}>
        <label className={label}>
          名称 <span className="font-normal text-tier-3">（字母、数字、- 或 _，最长 50）</span>
          <Input ref={field} value={name} maxLength={50} onChange={(e) => setName(e.target.value)} placeholder="product-docs" />
        </label>
        <label className={label}>
          描述 <span className="font-normal text-tier-3">（可选）</span>
          <Input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="产品文档与部署手册" />
        </label>
        {error && <p role="alert" className="m-0 text-sm text-destructive">{error}</p>}
        <ModalActions>
          <Button type="button" variant="outline" onClick={onClose}>取消</Button>
          <Button type="submit" disabled={!name.trim() || busy}>{busy && <Spinner size="sm" />}创建</Button>
        </ModalActions>
      </form>
    </Modal>
  )
}

/** Level 2: one kb's documents (GET /api/v1/kb/{name}/files). */
function KbFiles({ kb, narrow, now, onNotice, onBack, onConfirm }: {
  kb: KbRow
  narrow: boolean
  now: number
  onNotice(text: string | null): void
  onBack(): void
  onConfirm(c: Confirm | null): void
  run(c: Confirm): Promise<void>
}) {
  const base = `/api/v1/kb/${encodeURIComponent(kb.name)}`
  const list = useJson<unknown>(`${base}/files`)
  const rows = useMemo(() => fileRows(list.data), [list.data])
  // ragbase P1（async-ingest）：有行处于 pending/processing → 每 2s 轮询刷新，
  // 全部终态即停（不留常驻轮询）。reload 走 ref，避免 interval 随渲染重置。
  const polling = shouldPoll(rows)
  const reloadRef = useRef(list.reload)
  reloadRef.current = list.reload
  useEffect(() => {
    if (!polling) return
    const id = window.setInterval(() => reloadRef.current(), 2000)
    return () => window.clearInterval(id)
  }, [polling])
  // 终审 I5（设计 §4）：轮询超过 60s 仍未终态 → 提示服务可能中断，手动重新索引
  const [pollingSince, setPollingSince] = useState<number | null>(null)
  useEffect(() => {
    setPollingSince(polling ? (pollingSince ?? Date.now()) : null)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 仅在 polling 翻转时记起点
  }, [polling])
  const stale = isStalePolling(pollingSince, now)
  const [uploading, setUploading] = useState(false)
  const [editing, setEditing] = useState(false)
  const [selected, setSelected] = useState<string | null>(null)
  const [sort, setSort] = useState<ListSort>({ key: 'created', dir: 'desc' })
  const [page, setPage] = useState(1)
  const [query, setQuery] = useState('')
  const [search, setSearch] = useState<{ q: string; hits: Hit[]; loading: boolean; error: string | null } | null>(null)
  const [searchTick, setSearchTick] = useState(0)
  const searchRef = useRef<HTMLDivElement>(null)
  const skeleton = list.loading && !list.data
  const { reload } = list
  const refresh = useCallback(() => reload(), [reload])
  const uploads = useUploads(kb.name, refresh)
  const toggleSort = (key: string) => setSort((s) => (s.key === key ? { key, dir: s.dir === 'asc' ? 'desc' : 'asc' } : { key, dir: key === 'filename' ? 'asc' : 'desc' }))
  const busy = uploads.jobs.some((j) => j.state === 'queued' || j.state === 'uploading')

  // The in-kb search asks POST …/search once typing pauses (upstream's debounce pattern).
  useEffect(() => {
    const q = query.trim()
    if (!q) return setSearch(null)
    setSearch((s) => ({ q, hits: s?.hits ?? [], loading: true, error: null }))
    let live = true
    const id = window.setTimeout(() => {
      fetchJson(`/api/v1/kb/${encodeURIComponent(kb.name)}/search`, { body: { query: q } }).then(
        (d) => live && setSearch({ q, hits: searchHits(d), loading: false, error: null }),
        (e: unknown) => live && setSearch({ q, hits: [], loading: false, error: message(e) }),
      )
    }, 300)
    return () => {
      live = false
      window.clearTimeout(id)
    }
  }, [query, searchTick, kb.name])

  // "/" focuses the in-kb search (not while typing elsewhere).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      if (e.key !== '/' || e.metaKey || e.ctrlKey || e.altKey || (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)))) return
      e.preventDefault()
      searchRef.current?.querySelector('input')?.focus()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const sorted = useMemo(() => [...rows].sort((a, b) => {
    const key = sort.key === 'filename' ? (r: FileRow) => r.filename.toLowerCase() : (r: FileRow) => (Number.isFinite(r.created) ? r.created : 0)
    const dir = sort.dir === 'asc' ? 1 : -1
    return key(a) < key(b) ? -dir : key(a) > key(b) ? dir : 0
  }), [rows, sort])
  const shown = sorted.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE)
  const current = rows.find((r) => String(r.id) === selected) ?? null

  const reingest = (row: { id: number | string; filename: string }) =>
    void fetchJson(`${base}/files/${row.id}/reingest`, { body: {} })
      .then(() => { refresh(); void notify(`已重新索引「${row.filename}」`, { type: 'success' }) })
      .catch((e: unknown) => onNotice(`重新索引失败：${message(e)}`))

  const askDeleteFile = (row: { id: number | string; filename: string }) =>
    onConfirm({
      title: '删除这个文档？',
      text: `“${row.filename}”将从知识库移除，对话不再引用它。此操作不可撤销。`,
      action: '删除',
      done: '文档已删除',
      run: () => fetchJson(`${base}/files/${row.id}`, { method: 'DELETE' }).then(() => setSelected((s) => (s === String(row.id) ? null : s))),
    })
  const askDeleteKb = () =>
    onConfirm({
      title: '删除这个知识库？',
      text: `知识库「${kb.name}」及其全部文档与索引将被删除，不可恢复。`,
      action: '删除',
      done: '知识库已删除',
      run: () => fetchJson(base, { method: 'DELETE' }).then(() => onBack()),
    })
  const rebuild = () =>
    void fetchJson<{ ok: boolean; reingested?: number }>(`${base}/rebuild`, { body: {} })
      .then((d) => { refresh(); void notify(`已重建 ${d?.reingested ?? 0} 个文件的索引`, { type: 'success' }) })
      .catch((e: unknown) => onNotice(`重建索引失败：${message(e)}`))

  const fileCell = (r: Row) => (
    <span className="flex min-w-0 items-center gap-2.5">
      <span aria-hidden className="flex size-6 shrink-0 items-center justify-center rounded-sm bg-muted text-muted-foreground [&_svg]:size-3.5"><FileText /></span>
      <span className="flex min-w-0 flex-col">
        <span className={cn('block truncate font-medium text-foreground', narrow ? 'max-w-[12.5rem]' : 'max-w-[24rem]')}>{r.filename}</span>
        {narrow && <span className="truncate text-xs font-normal text-tier-3">{`${r.statusLabel} · ${r.chunks} 块`}</span>}
        {narrow && r.error && <span className="truncate text-xs font-normal text-destructive">{r.error}</span>}
      </span>
    </span>
  )
  // One row shape for both views: a document row, or a search hit carrying its
  // content and L2 score (ragbase: smaller distance = more relevant).
  type Row = Omit<FileRow, 'id'> & { id: string; content?: string; score?: number }
  const wide = (cols: ListColumn<Row>[]) => (narrow ? [] : cols)
  const columns: ListColumn<Row>[] = skeleton
    ? skeletonColumns(narrow, narrow ? ['文件名', '时间'] : ['文件名', '状态', '块数', '时间'])
    : search
      ? [
          {
            key: 'filename', label: '文件名', render: (r) => (
              <span className="flex min-w-0 items-center gap-2.5">
                <span aria-hidden className="flex size-6 shrink-0 items-center justify-center rounded-sm bg-muted text-muted-foreground [&_svg]:size-3.5"><FileText /></span>
                <span className="flex min-w-0 flex-col">
                  <span className={cn('block truncate font-medium text-foreground', narrow ? 'max-w-[12.5rem]' : 'max-w-[16rem]')}>{r.filename}</span>
                  {narrow && <span className="line-clamp-2 text-xs font-normal whitespace-normal text-muted-foreground"><Marked segments={snippet(r.content ?? '', search.q, 100)} /></span>}
                </span>
              </span>
            ),
          },
          ...wide([{ key: 'match', label: '片段', render: (r) => <span className="line-clamp-2 block max-w-[36rem] min-w-[16rem] py-1.5 whitespace-normal"><Marked segments={snippet(r.content ?? '', search.q)} /></span> }]),
          { key: 'relevance', label: '相关度', align: 'end', render: (r) => { const pct = similarityPct(r.score ?? null); return pct == null ? '—' : <Relevance pct={pct} /> } },
        ]
      : [
        { key: 'filename', label: '文件名', render: fileCell },
        ...wide([
          { key: 'status', label: '状态', render: (r) => (
            <span className="flex min-w-0 items-center gap-2">
              <Pill tone={r.tone}>{r.statusLabel}</Pill>
              {r.error && <span className="truncate text-xs text-destructive" title={r.error ?? undefined}>{r.error}</span>}
            </span>
          ) },
          { key: 'chunks', label: '块数', align: 'end' as const, render: (r) => <span className="tabular-nums">{r.chunks}</span> },
        ]),
        { key: 'created', label: '时间', align: 'end', render: (r) => timeCell(r.created, now) },
        { key: 'actions', label: '', align: 'end', render: (r) => (
          <DropdownMenu>
            <DropdownMenuTrigger asChild><Button variant="ghost" size="icon-sm" aria-label={`更多「${r.filename}」操作`} className="text-muted-foreground"><MoreHorizontal aria-hidden /></Button></DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onSelect={() => reingest(r)}><Upload aria-hidden />重新索引</DropdownMenuItem>
              <DropdownMenuItem disabled={busy} className="text-destructive focus:text-destructive [&_svg]:!text-destructive" onSelect={() => askDeleteFile(r)}><Trash aria-hidden />删除文档</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        ) },
      ]

  const toolbar = (
    <span className="flex w-full items-center gap-1">
      <Button variant="ghost" size="sm" className="-ml-2" onClick={onBack}><ChevronLeft aria-hidden />全部知识库</Button>
      <span ref={searchRef} className="min-w-[12rem] flex-1 basis-full sm:max-w-xs sm:basis-auto">
        <TemplateSearch label="在知识库内搜索" value={query} onChange={setQuery} placeholder="在知识库内搜索" shortcut="/" />
      </span>
      <span className="flex-1" />
      <Button size="sm" onClick={() => setUploading(true)}><Upload aria-hidden />上传文档</Button>
      <DropdownMenu>
        <DropdownMenuTrigger asChild><Button variant="ghost" size="icon-sm" aria-label="更多知识库操作" className="text-muted-foreground"><MoreHorizontal aria-hidden /></Button></DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem onSelect={() => setEditing(true)}>编辑描述</DropdownMenuItem>
          <DropdownMenuItem disabled={skeleton} onSelect={rebuild}>重建索引</DropdownMenuItem>
          <DropdownMenuItem className="text-destructive focus:text-destructive [&_svg]:!text-destructive" onSelect={askDeleteKb}><Trash aria-hidden />删除知识库</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </span>
  )

  const outline = (label: string, onClick: () => void) => <Button size="sm" variant="outline" onClick={onClick}>{label}</Button>
  const empty = search ? (
    search.error ? (
      <StateBlock alert icon={<CircleAlert />} title="搜索失败" line={search.error} action={outline('重试', () => setSearchTick((t) => t + 1))} />
    ) : search.loading ? (
      <div className="flex w-full items-center justify-center gap-2 py-8 text-sm text-muted-foreground">
        <Spinner size="sm" tone="muted" /> 正在搜索知识库
      </div>
    ) : (
      <StateBlock icon={<SearchX />} title={`没有匹配“${search.q}”的内容`} line="换个说法，或上传更多文档。" action={outline('清除搜索', () => setQuery(''))} />
    )
  ) : list.error && !list.data ? (
    <StateBlock alert icon={<CircleAlert />} title="文档加载失败" line={list.error} action={outline('重试', refresh)} />
  ) : (
    <StateBlock icon={<FileText />} title="还没有文档" line="上传 PDF、Word（docx）、Excel（xlsx）、txt、Markdown 文件，索引后即可被对话检索引用。" action={<Button size="sm" onClick={() => setUploading(true)}><Upload aria-hidden />上传文档</Button>} />
  )

  const footer = search ? (
    search.hits.length > 0 && (
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 py-3 text-xs text-tier-3" aria-live="polite">
        <span>{`${search.hits.length} 个结果 · “${search.q}” · 相关度按语义距离排序（距离越小越相关）`}</span>
        {search.loading && <Spinner size="sm" tone="muted" />}
        <Button variant="link" size="xs" onClick={() => setQuery('')}>清除搜索</Button>
      </div>
    )
  ) : rows.length > PAGE_SIZE ? (
    <ListPagination page={page} pageSize={PAGE_SIZE} total={rows.length} onPage={setPage} hints={!narrow} />
  ) : undefined

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col" data-drill={narrow && current ? '' : undefined}>
      {stale && (
        <p role="alert" data-aiui-stale-polling="" className="m-0 mb-2 rounded-md bg-warning-soft px-3 py-2 text-sm text-foreground">
          文档索引时间过长（超过 60 秒仍未完成），服务可能在索引过程中中断——请稍后在文档操作里「重新索引」，或重启服务后重试。
        </p>
      )}
      <ListDetail<Row>
        label={`知识库 ${kb.name}`}
        columns={columns}
        rows={skeleton
          ? Array.from({ length: 6 }, (_, i) => ({ id: `f-${i}`, filename: '', status: '', statusLabel: '', tone: 'idle' as const, failed: false, chunks: 0, error: null, created: Number.NaN }))
          : search
            ? search.hits.map((h) => ({ id: `h-${h.chunkId}`, filename: h.filename, status: '', statusLabel: '', tone: 'idle' as const, failed: false, chunks: 0, error: null, created: Number.NaN, content: h.content, score: h.score }))
            : shown.map((r) => ({ ...r, id: String(r.id) }))}
        selectedId={search ? null : selected}
        onSelect={(id) => !skeleton && !search && setSelected(id)}
        {...(skeleton || search ? {} : { sort, onSort: toggleSort })}
        toolbar={toolbar}
        detailTitle={search ? undefined : current?.filename}
        detail={search || !current ? undefined : <FileDetail row={current} now={now} narrow={narrow} onBack={() => setSelected(null)} onReingest={() => reingest(current)} onDelete={() => askDeleteFile(current)} />}
        empty={empty}
        footer={skeleton ? undefined : footer}
      />
      <UploadsDialog open={uploading} jobs={uploads.jobs} progress={uploads.add} onClose={() => { setUploading(false); uploads.clear() }} />
      <EditDescDialog open={editing} kb={kb} onClose={() => setEditing(false)} onNotice={onNotice} onSaved={() => { setEditing(false); onBack(); void notify('描述已更新', { type: 'success' }) }} />
    </div>
  )
}

function FileDetail({ row, now, narrow, onBack, onReingest, onDelete }: { row: FileRow; now: number; narrow: boolean; onBack(): void; onReingest(): void; onDelete(): void }) {
  const info = fileStatus(row.status)
  return (
    <div className="flex flex-col gap-5">
      {narrow && <Button variant="ghost" size="sm" className="-ml-2 self-start" onClick={onBack}><ChevronLeft aria-hidden />全部文档</Button>}
      <Facts
        items={[
          { label: '状态', value: <Pill tone={info.tone}>{row.statusLabel}</Pill> },
          { label: '类型', value: fileType(row.filename) },
          { label: '块数', value: String(row.chunks) },
          { label: '上传', value: Number.isFinite(row.created) ? <span title={fullTime(row.created)}>{ago(row.created, now)}</span> : '—' },
        ]}
      />
      {row.error && <p role="alert" className="m-0 rounded-md bg-danger-soft px-3 py-2 text-sm text-destructive">{row.error}</p>}
      <div className="flex gap-2">
        <Button variant="outline" size="sm" onClick={onReingest}><Upload aria-hidden />重新索引</Button>
        <Button variant="destructive" size="sm" onClick={onDelete}><Trash aria-hidden />删除文档</Button>
      </div>
    </div>
  )
}

function UploadsDialog({ open, jobs, progress, onClose }: { open: boolean; jobs: readonly Job[]; progress(files: Iterable<File>): void; onClose(): void }) {
  const [over, setOver] = useState(false)
  const finished = jobs.filter((j) => j.state === 'done' || j.state === 'failed').length
  const working = jobs.some((j) => j.state === 'queued' || j.state === 'uploading')
  return (
    <Modal open={open} onOpenChange={(o) => !o && onClose()} title="上传文档" description="文件提交后服务器在后台索引；索引完成后，绑定此库的对话即可检索引用。">
      <div className="flex flex-col gap-4">
        <label
          data-over={over || undefined}
          className="flex cursor-pointer flex-col items-center gap-2 rounded-xl border border-dashed border-input px-4 py-8 text-center focus-within:ring-2 focus-within:ring-ring hover:bg-muted data-[over]:border-primary data-[over]:bg-accent-soft"
          onDragOver={(e) => { e.preventDefault(); setOver(true) }}
          onDragLeave={() => setOver(false)}
          onDrop={(e) => { e.preventDefault(); setOver(false); progress(e.dataTransfer.files) }}
        >
          <span aria-hidden className="flex size-10 items-center justify-center rounded-lg bg-muted text-muted-foreground [&_svg]:size-5"><Upload /></span>
          <span className="text-sm font-medium text-foreground">拖入文件，或 <span className="text-link underline underline-offset-2">选择文件</span></span>
          <span className="text-xs text-tier-3">PDF、Word（docx）、Excel（xlsx）、txt、Markdown 文件。</span>
          <input type="file" multiple accept=".pdf,.docx,.xlsx,.md,.markdown,.txt" aria-label="选择文件" className="sr-only" onChange={(e) => { if (e.target.files?.length) progress(e.target.files); e.target.value = '' }} />
        </label>
        {jobs.length > 0 && (
          <div className="flex flex-col gap-3" aria-live="polite">
            <div className="flex items-center gap-3">
              <Progress value={(finished / jobs.length) * 100} aria-label="上传进度" className="flex-1" />
              <span className="text-xs text-tier-3 tabular-nums">{`${finished} / ${jobs.length}`}</span>
            </div>
            <ul className="m-0 flex max-h-48 list-none flex-col gap-2 overflow-auto p-0">
              {jobs.map((j) => (
                <li key={j.key} className="flex min-w-0 items-start gap-2 text-sm">
                  <span className="mt-0.5 flex size-4 shrink-0 items-center justify-center text-muted-foreground [&_svg]:size-4">{j.state === 'uploading' ? <Spinner size="sm" tone="muted" /> : j.state === 'failed' ? <CircleAlert className="text-destructive" aria-hidden /> : <FileText aria-hidden />}</span>
                  <span className="flex min-w-0 flex-1 flex-col"><span className="truncate text-foreground">{j.file.name}</span>{j.error && <span className="text-xs text-destructive">{j.error}</span>}</span>
                  <span className={cn('shrink-0 text-xs', j.state === 'done' ? 'text-success' : j.state === 'failed' ? 'text-destructive' : 'text-tier-3')}>{JOB_LABEL[j.state]}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
        <ModalActions>
          <Button variant="outline" onClick={onClose}>{jobs.length && !working ? '完成' : '关闭'}</Button>
        </ModalActions>
      </div>
    </Modal>
  )
}

function EditDescDialog({ open, kb, onClose, onNotice, onSaved }: { open: boolean; kb: KbRow; onClose(): void; onNotice(text: string | null): void; onSaved(): void }) {
  const [description, setDescription] = useState(kb.description)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    if (open) setDescription(kb.description)
  }, [open, kb.description])

  const save = async () => {
    setBusy(true)
    setError(null)
    try {
      await fetchJson(`/api/v1/kb/${encodeURIComponent(kb.name)}`, { method: 'PUT', body: { description: description.trim() } })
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
    <Modal open={open} onOpenChange={(o) => !o && onClose()} title="编辑描述" description={`知识库「${kb.name}」`}>
      <form className="flex flex-col gap-4" onSubmit={(e) => { e.preventDefault(); if (!busy) void save() }}>
        <label className={label}>
          描述 <span className="font-normal text-tier-3">（可选）</span>
          <Input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="这个库存放什么内容" />
        </label>
        {error && <p role="alert" className="m-0 text-sm text-destructive">{error}</p>}
        <ModalActions>
          <Button type="button" variant="outline" onClick={onClose}>取消</Button>
          <Button type="submit" disabled={busy}>{busy && <Spinner size="sm" />}保存</Button>
        </ModalActions>
      </form>
    </Modal>
  )
}

export default KnowledgePage
