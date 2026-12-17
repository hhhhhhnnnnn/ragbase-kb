/**
 * ComposerToolMode — composer 内的工具权限三档触发器（tool-permission-mode Task 6）。
 * 视觉标准 = docs/superpowers/prototypes/tool-permission-mode/explore/a.html：
 * 触发器照抄 [data-composer-model] 语法（composer.css 同槽规则），菜单向上浮出，
 * 三行 = 图标 + 档名 + 一句描述，当前档软强调 + 勾，底注「会话记住档位」。
 * 位置 = 附件钮右侧（底行左端，ChatPage 参照位）。
 */
import { useEffect, useRef, useState, type ReactNode } from 'react'

export type ToolMode = 'view' | 'ask' | 'allow'

const MODES: ReadonlyArray<{ value: ToolMode; label: string; desc: string; icon: ReactNode }> = [
  {
    value: 'view',
    label: '仅查看',
    desc: '不调用任何工具，仅基于知识库与对话作答',
    icon: (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z" />
        <circle cx="12" cy="12" r="3" />
      </svg>
    ),
  },
  {
    value: 'ask',
    label: '每次询问',
    desc: '名单内工具每次调用前先征求你的同意',
    icon: (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <circle cx="12" cy="12" r="10" />
        <path d="M9.1 9a3 3 0 0 1 5.8 1c0 2-3 2.2-3 4" />
        <path d="M12 17h.01" />
      </svg>
    ),
  },
  {
    value: 'allow',
    label: '完全同意',
    desc: '名单内工具直接执行，不再询问',
    icon: (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M12 2 4 5.5V11c0 5.2 8 11 8 11s8-5.8 8-11V5.5L12 2Z" />
        <path d="m9 11.5 2 2 4-4.5" />
      </svg>
    ),
  },
]

const ShieldIcon = (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M12 2 4 5.5V11c0 5.2 8 11 8 11s8-5.8 8-11V5.5L12 2Z" />
    <path d="m9 11.5 2 2 4-4.5" />
  </svg>
)

const ChevronIcon = (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" data-chevron="true">
    <path d="m6 9 6 6 6-6" />
  </svg>
)

const CheckIcon = (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" data-check="true">
    <path d="m5 12 5 5 9-10" />
  </svg>
)

export function ComposerToolMode({ value, onChange, defaultOpen = false }: {
  value: ToolMode
  onChange: (mode: ToolMode) => void
  /** 静态渲染/测试用：初始展开菜单（生产恒 false）。 */
  defaultOpen?: boolean
}) {
  const [open, setOpen] = useState(defaultOpen)
  const root = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    const onDoc = (e: MouseEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onDoc)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDoc)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  const current = MODES.find((m) => m.value === value) ?? MODES[1]
  const warn = current.value === 'allow' ? '（名单内工具将直接执行，不再询问）' : ''

  return (
    <div ref={root} className="relative min-w-0" data-composer-toolmode="">
      <button
        type="button"
        data-composer-toolmode-trigger=""
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`工具权限：${current.label}${warn}`}
        title={`工具权限：${current.label}${warn}`}
        onClick={() => setOpen((o) => !o)}
      >
        {ShieldIcon}
        <span data-label="">{current.label}</span>
        {ChevronIcon}
      </button>
      {open && (
        <div role="menu" aria-label="工具权限" data-composer-toolmode-menu="">
          {MODES.map((m) => (
            <button
              key={m.value}
              type="button"
              role="menuitemradio"
              data-tool-mode={m.value}
              aria-checked={m.value === value}
              className={m.value === value ? 'selected' : undefined}
              onClick={() => {
                onChange(m.value)
                setOpen(false)
              }}
            >
              {m.icon}
              <span className="min-w-0">
                <span className="block text-[13px] font-medium leading-tight text-foreground" data-mode-label="">{m.label}</span>
                <span className="mt-0.5 block text-xs leading-snug text-muted-foreground">{m.desc}</span>
              </span>
              {m.value === value && CheckIcon}
            </button>
          ))}
          <div data-menu-note="">当前会话记住所选档位，下一轮生效</div>
        </div>
      )}
    </div>
  )
}
