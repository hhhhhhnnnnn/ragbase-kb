import type { ToolCall } from '../chat/model'

/** B 方向工具行：→ 函数名 参数 ✓（单行）；结果作为下一行小字；历史行无结果（§9-1）。 */
export default function ToolCard({
  call,
  settled,
  streaming,
}: {
  call: ToolCall
  settled?: boolean
  streaming?: boolean
}) {
  const hasResult = call.result !== undefined
  return (
    <div>
      <div className="tcall-row">
        <span className="arrow">→</span>
        <span className="fn">{call.name}</span>
        <span className="args">{JSON.stringify(call.arguments)}</span>
        {hasResult ? (
          <span className="t-ok">✓ 完成</span>
        ) : streaming ? (
          <span className="t-run">运行中…</span>
        ) : (
          settled && <span className="t-hist">历史记录不含结果</span>
        )}
      </div>
      {hasResult && <div className="result-line mono">{call.result}</div>}
    </div>
  )
}
