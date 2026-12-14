import type { ApprovalCall } from '../chat/model'

/** M10b-5 方向 C「关口」：守门白卡（白底大圆角 + accent 徽章 + 实底主按钮）。
 * 色彩全部走现有 CSS tokens；busy 时双钮禁用（resume 流进行中）。 */
export default function ApprovalCard({
  calls,
  onDecide,
  busy,
}: {
  calls: ApprovalCall[]
  onDecide: (d: 'approve' | 'reject') => void
  busy?: boolean
}) {
  return (
    <div className="approval-card">
      <div className="gate-head">
        <div className="shield">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
            <path
              d="M12 3l7 3v5c0 4.5-3 8.2-7 10-4-1.8-7-5.5-7-10V6l7-3z"
              stroke="var(--accent)"
              strokeWidth="1.8"
              strokeLinejoin="round"
            />
            <path
              d="M9.2 12.1l2 2 3.6-3.9"
              stroke="var(--accent)"
              strokeWidth="1.8"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </div>
        <div>
          <div className="t1">需要你的批准</div>
          <div className="t2">模型请求调用以下工具，需要你的确认</div>
        </div>
      </div>
      {calls.map((c) => (
        <div key={c.id ?? c.name}>
          <div className="tool-chip">{c.name}</div>
          <pre className="args">{JSON.stringify(c.arguments, null, 2)}</pre>
        </div>
      ))}
      <div className="verdict">
        <button className="btn-ok" disabled={busy} onClick={() => onDecide('approve')}>
          批准执行
        </button>
        <button className="btn-no" disabled={busy} onClick={() => onDecide('reject')}>
          拒绝
        </button>
      </div>
      <div className="foot">批准后模型将基于执行结果继续回答；拒绝会如实告知模型本次未执行。</div>
    </div>
  )
}
