/**
 * The chat list a frame draws (meta.chat.sessions 'frame'), over the
 * `sessions` feed builtin.chat provides. Renders nothing while no provider
 * is on (the chat built-in disabled), so a frame never crashes without it.
 *
 * ragbase P1：行 hover 操作（重命名/绑定知识库/删除，回调给出才渲染），
 * 改名内联表单、删除行内确认——与 chat-engine/SessionRail 同一交互语言。
 */
import { useMemo, useState } from 'react'
import { BookOpen, CirclePause, Pencil, Search, Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/utils'
import { useMinuteClock } from './clock'
import { relativeTime } from './format'
import { NavSection } from './NavList'
import { navRowClass, type KitSize } from './rows'
import { useSessions } from './useSessions'

export interface SessionListProps {
  title?: string
  /** Show at most this many (the newest first, as the feed orders them). */
  limit?: number
  /**
   * A search box over titles: always shown (true), or behind a magnifier in
   * the title row ('toggle'), for a frame whose sidebar already has a
   * search entry (one search, not two stacked).
   */
  search?: boolean | 'toggle'
  size?: KitSize
  /** After a session is opened (the frame goes to its chat page, a sheet closes). */
  onOpen?(sessionId: string): void
  /** Each row ends with when the chat was last active (Now, 2h, Yesterday…). */
  showTime?: boolean
  /** Clock for `showTime` (tests). Default: now, refreshed every minute. */
  now?: number
  /** Sessions with an approval waiting: a "Waiting" label instead of the time. */
  waitingIds?: ReadonlySet<string>
  /** ragbase P1：行操作——重命名（内联表单，给出才渲染该操作钮）。 */
  onRename?(id: string, title: string): void
  /** ragbase P1：行操作——删除（行内确认后回调）。 */
  onDelete?(id: string): void
  /** ragbase P1：行操作——绑定知识库（父级弹绑库 Modal）。 */
  onBindKb?(id: string): void
  className?: string
}

/** 行内改名表单：Enter 提交、Escape 取消（同 SessionRail.RenameField 语言）。 */
function RenameForm({ initial, onSubmit, onCancel }: { initial: string; onSubmit(title: string): void; onCancel(): void }) {
  const [value, setValue] = useState(initial)
  const submit = () => {
    const title = value.trim()
    if (!title || title === initial) return onCancel()
    onSubmit(title)
  }
  return (
    <form
      className="px-1 py-0.5"
      onSubmit={(e) => { e.preventDefault(); submit() }}
    >
      <Input
        autoFocus
        value={value}
        maxLength={200}
        aria-label="会话名称"
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            e.preventDefault()
            e.stopPropagation() // 上层的 sheet/palette 不因 Esc 误关
            onCancel()
          }
        }}
        className="h-8 bg-background"
      />
    </form>
  )
}

export function SessionList({
  title = 'Recent chats',
  limit,
  search = false,
  size = 'default',
  onOpen,
  showTime = false,
  now,
  waitingIds,
  onRename,
  onDelete,
  onBindKb,
  className,
}: SessionListProps) {
  const sessions = useSessions()
  const minute = useMinuteClock()
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  // 当前行操作态：改名表单或删除确认（同一时间只有一行处于操作态）
  const [rowState, setRowState] = useState<{ id: string; mode: 'rename' | 'confirm' } | null>(null)
  const shown = useMemo(() => {
    const all = sessions?.state.sessions ?? []
    const q = query.trim().toLowerCase()
    const hits = q ? all.filter((s) => s.title.toLowerCase().includes(q)) : all
    return limit ? hits.slice(0, limit) : hits
  }, [sessions?.state.sessions, query, limit])
  if (!sessions) return null
  const { feed, state } = sessions
  const touch = size === 'touch'
  const clock = now ?? minute

  return (
    <div className={cn('flex min-h-0 flex-col gap-2', className)} data-aiui-session-list="">
      <NavSection
        title={title}
        size={size}
        className="flex-1"
        action={
          search === 'toggle' ? (
            <button
              type="button"
              className={cn('flex items-center justify-center rounded-md text-muted-foreground outline-none hover:bg-sidebar-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring', touch ? 'size-11' : 'size-7')}
              aria-label={open ? '关闭会话搜索' : '搜索会话'}
              aria-expanded={open}
              onClick={() => {
                if (open) setQuery('')
                setOpen((v) => !v)
              }}
            >
              <Search aria-hidden="true" className="size-3.5" />
            </button>
          ) : undefined
        }
      >
        {(search === true || (search === 'toggle' && (open || query))) && (
          <div className="relative">
            <Search aria-hidden="true" className={cn('pointer-events-none absolute top-1/2 -translate-y-1/2 text-tier-3', touch ? 'left-3 size-4' : 'left-2.5 size-3.5')} />
            <Input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜索会话"
              aria-label="搜索会话"
              autoFocus={search === 'toggle'}
              onKeyDown={(e) => {
                if (e.key === 'Escape' && search === 'toggle') {
                  setQuery('')
                  setOpen(false)
                }
              }}
              className={cn('bg-background', touch ? 'h-11 pl-9 text-base' : 'h-8 pl-8')}
            />
          </div>
        )}
        {state.loading && state.sessions.length === 0 ? (
          <div role="status" aria-label="Loading chats" className="flex flex-col gap-1.5 px-2 py-1">
            <Skeleton className="h-4 w-4/5" />
            <Skeleton className="h-4 w-3/5" />
          </div>
        ) : shown.length === 0 ? (
          <p className="m-0 px-2 text-xs text-muted-foreground">{query ? '没有匹配的会话。' : '还没有会话。'}</p>
        ) : (
          <ul className="m-0 flex min-h-0 list-none flex-col gap-0.5 overflow-y-auto p-0">
            {shown.map((s) => {
              const active = s.id === state.activeId
              const running = state.runningIds.has(s.id)
              const waiting = !!waitingIds?.has(s.id)
              const time = showTime && !running && !waiting ? relativeTime(s.updatedAt, clock) : ''
              const st = rowState?.id === s.id ? rowState : null
              const hasActions = !!(onRename || onDelete || onBindKb)
              if (st?.mode === 'rename') {
                return (
                  <li key={s.id}>
                    <RenameForm
                      initial={s.title}
                      onCancel={() => setRowState(null)}
                      onSubmit={(title) => {
                        setRowState(null)
                        onRename?.(s.id, title)
                      }}
                    />
                  </li>
                )
              }
              if (st?.mode === 'confirm') {
                return (
                  <li
                    key={s.id}
                    className="rounded-md bg-muted px-2 py-2"
                    data-aiui-session={s.id}
                    onKeyDown={(e) => {
                      if (e.key === 'Escape') {
                        e.preventDefault()
                        e.stopPropagation()
                        setRowState(null)
                      }
                    }}
                  >
                    <p className="m-0 truncate text-sm text-foreground">删除「{s.title}」？会话及其消息将被删除。</p>
                    <div className="mt-2 flex gap-1.5">
                      <Button size="xs" variant="destructive" onClick={() => { setRowState(null); onDelete?.(s.id) }}>删除</Button>
                      <Button size="xs" variant="ghost" onClick={() => setRowState(null)} autoFocus>取消</Button>
                    </div>
                  </li>
                )
              }
              return (
                <li key={s.id} className="group/item relative">
                  <button
                    type="button"
                    aria-current={active ? 'true' : undefined}
                    data-aiui-session={s.id}
                    className={cn(navRowClass(size, active))}
                    onClick={() => {
                      feed.select(s.id)
                      onOpen?.(s.id)
                    }}
                  >
                    <span className="min-w-0 flex-1 truncate">
                      {s.title}
                      {/* P4：会话绑定的智能体身份角标；悬空/停用 → 灰字回落提示 */}
                      {s.agentMissing ? (
                        <span className="ml-1 text-[10px] text-tier-3">（原智能体已删除）</span>
                      ) : s.agent ? (
                        <span className="ml-1 text-[10px] text-tier-3">· {s.agent}</span>
                      ) : null}
                    </span>
                    {waiting ? (
                      <span className="flex shrink-0 items-center gap-1 text-xs font-medium text-warning group-hover/item:opacity-0 group-focus-within/item:opacity-0">
                        <CirclePause aria-hidden="true" className="size-3.5" />
                        待审批
                      </span>
                    ) : running ? (
                      <span className="flex shrink-0 items-center gap-1 text-xs font-medium text-warning group-hover/item:opacity-0 group-focus-within/item:opacity-0">
                        <span aria-hidden="true" className="size-1.5 rounded-full bg-warning" />
                        Running
                      </span>
                    ) : time ? (
                      <span className="shrink-0 text-xs text-tier-3 tabular-nums group-hover/item:opacity-0 group-focus-within/item:opacity-0">{time}</span>
                    ) : null}
                  </button>
                  {/* hover / 键盘聚焦时显示行操作；触屏（无 hover）常显——同 SessionRail。
                      回调一个都没给 → 整组不渲染（无回调的列表保持原样） */}
                  {hasActions && (
                    <div
                      className="absolute right-1 top-1/2 hidden -translate-y-1/2 gap-0.5 group-focus-within/item:flex group-hover/item:flex [@media(hover:none)]:flex"
                      data-aiui-session-actions
                    >
                    {onRename && (
                      <Button variant="ghost" size="icon-xs" className="text-muted-foreground hover:text-foreground" aria-label={`重命名「${s.title}」`} onClick={() => setRowState({ id: s.id, mode: 'rename' })}>
                        <Pencil aria-hidden="true" />
                      </Button>
                    )}
                    {onBindKb && (
                      <Button variant="ghost" size="icon-xs" className="text-muted-foreground hover:text-foreground" aria-label={`锁定知识库「${s.title}」`} onClick={() => onBindKb(s.id)}>
                        <BookOpen aria-hidden="true" />
                      </Button>
                    )}
                    {onDelete && (
                      <Button variant="ghost" size="icon-xs" className="text-muted-foreground hover:text-destructive" aria-label={`删除「${s.title}」`} onClick={() => setRowState({ id: s.id, mode: 'confirm' })}>
                        <Trash2 aria-hidden="true" />
                      </Button>
                    )}
                    </div>
                  )}
                </li>
              )
            })}
          </ul>
        )}
      </NavSection>
    </div>
  )
}
