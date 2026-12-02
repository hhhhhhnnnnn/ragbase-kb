import type { Ref } from '../chat/model'

/** 运行详情面板的引用行（[n] 锚点目标：消息内 [n] 角标链接跳到这里）。 */
export default function RefRows({ refs }: { refs: Ref[] }) {
  return (
    <>
      {refs.map((r, i) => (
        <div key={i} id={`ref-${i + 1}`} className="ref-row">
          <b>[{i + 1}] {r.filename}</b>
          <span className="s">{r.score != null ? r.score.toFixed(3) : ''}</span>
          <br />
          {r.title || '未命名片段'}
        </div>
      ))}
    </>
  )
}
