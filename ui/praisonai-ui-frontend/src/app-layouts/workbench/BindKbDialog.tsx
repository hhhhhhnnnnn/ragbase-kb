/**
 * ragbase P2：会话锁定知识库 Modal（workbench 侧栏行操作「锁定知识库」打开）。
 * 数据源 GET /api/knowledge（登录用户可见的库），提交 PATCH /sessions/{id} {kb}
 * （null = 解除锁定）——回调由 Frame 接 SessionsFeed.bindKb。
 * 语义（设计 §5.6）：锁定 → 知识库问答只检索此库；不锁定 → 检索全部知识库。
 */
import { useEffect, useState } from 'react'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Spinner } from '@/components/ui/spinner'
import { fetchJson } from '@/sdk/services'
import { cn } from '@/lib/utils'

interface KbOption { name: string; description: string }

export function BindKbDialog({ sessionId, sessionTitle, current, onClose, onBind }: {
  sessionId: string
  sessionTitle: string
  /** 当前绑定（行数据携带的 kbName；未绑定 null）。 */
  current: string | null
  onClose(): void
  onBind(kb: string | null): void
}) {
  const [kbs, setKbs] = useState<KbOption[] | null>(null)
  const [value, setValue] = useState<string>(current ?? '')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    let live = true
    fetchJson<{ kbs: KbOption[] }>('/api/knowledge')
      .then((d) => { if (live) setKbs(Array.isArray(d?.kbs) ? d.kbs : []) })
      .catch(() => { if (live) setKbs([]) }) // 加载失败视作无库可选，仍可解绑
    return () => { live = false }
  }, [])
  const submit = () => {
    setBusy(true)
    onBind(value ? value : null)
    onClose()
  }
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-sm" data-aiui-bind-kb={sessionId}>
        <DialogHeader>
          <DialogTitle>锁定检索范围</DialogTitle>
          <DialogDescription>
            会话「{sessionTitle}」锁定后，知识库问答只检索此库；不锁定则检索你的全部知识库。
          </DialogDescription>
        </DialogHeader>
        {kbs === null ? (
          <p className="m-0 flex items-center gap-2 text-sm text-muted-foreground">
            <Spinner size="sm" /> 正在加载知识库
          </p>
        ) : kbs.length === 0 ? (
          <p className="m-0 text-sm text-muted-foreground">还没有可锁定的知识库。先到「知识库」页新建并上传文档。</p>
        ) : (
          <div className="flex flex-col gap-1" role="radiogroup" aria-label="选择知识库">
            <KbOptionRow label="不锁定（检索全部知识库）" checked={value === ''} onSelect={() => setValue('')} />
            {kbs.map((k) => (
              <KbOptionRow key={k.name} label={k.name} hint={k.description} checked={value === k.name} onSelect={() => setValue(k.name)} />
            ))}
          </div>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>取消</Button>
          <Button disabled={kbs === null || busy} onClick={submit}>
            {busy && <Spinner size="sm" />}
            {value ? '锁定' : '解除锁定'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function KbOptionRow({ label, hint, checked, onSelect }: { label: string; hint?: string; checked: boolean; onSelect(): void }) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={checked}
      onClick={onSelect}
      className={cn(
        'flex min-w-0 flex-col rounded-md border px-3 py-2 text-left outline-none focus-visible:ring-2 focus-visible:ring-ring',
        checked ? 'border-primary bg-accent-soft' : 'border-border hover:bg-muted/60',
      )}
    >
      <span className="text-sm font-medium text-foreground">{label}</span>
      {hint && <span className="truncate text-xs text-muted-foreground">{hint}</span>}
    </button>
  )
}
