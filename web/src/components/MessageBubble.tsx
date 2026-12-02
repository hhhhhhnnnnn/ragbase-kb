import ReactMarkdown from 'react-markdown'
import type { ChatMessage } from '../chat/model'
import { ErrorBanner, McpWarningBanner, NoHitBanner } from './Banners'
import ToolCard from './ToolCard'

/** [n] 引用角标 → 运行详情面板锚点（#ref-n）；Markdown 原生链接，不加插件。 */
function linkifyRefs(text: string): string {
  return text.replace(/\[(\d+)\]/g, '[$1](#ref-$1)')
}

export default function MessageBubble({
  message,
  streaming,
  isLast,
}: {
  message: ChatMessage
  streaming?: boolean
  isLast?: boolean
}) {
  const isUser = message.role === 'user'
  if (isUser) {
    return (
      <div className="msg-u">{message.content}</div>
    )
  }
  const live = streaming === true && isLast === true
  return (
    <div className="msg-a">
      <div className="meta">
        <span className="tag">ragbase</span>
        {message.toolCalls?.length ? `${message.toolCalls.length} 次工具调用` : null}
        {live ? <span>· 流式中</span> : null}
      </div>
      {message.warnings?.map((w, i) => (
        <McpWarningBanner key={i} w={w} />
      ))}
      {message.noHit && <NoHitBanner />}
      {message.toolCalls?.map((c, i) => (
        <ToolCard key={i} call={c} settled={message._done} streaming={live && i === message.toolCalls!.length - 1 && !c.result} />
      ))}
      {message.content && (
        <div className="answer">
          <ReactMarkdown>{linkifyRefs(message.content)}</ReactMarkdown>
          {live && <span className="stream">▍</span>}
        </div>
      )}
      {message.refs && message.refs.length > 0 && (
        <div className="refchips">
          {message.refs.map((r, i) => (
            <a key={i} href={`#ref-${i + 1}`}>
              [{i + 1}] {r.filename}
            </a>
          ))}
        </div>
      )}
      {message.error && <ErrorBanner detail={message.error} />}
    </div>
  )
}
