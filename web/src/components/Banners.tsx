import { Alert } from 'antd'
import type { StreamWarning } from '../chat/model'

export function NoHitBanner() {
  return (
    <Alert
      type="info"
      banner
      style={{ marginBottom: 8 }}
      message="知识库未命中，本次回答未引用知识库资料"
    />
  )
}

export function McpWarningBanner({ w }: { w: StreamWarning }) {
  return (
    <Alert
      type="warning"
      banner
      style={{ marginBottom: 8 }}
      message={`MCP「${w.server}」连接失败已跳过：${w.detail}`}
    />
  )
}

export function ErrorBanner({ detail }: { detail: string }) {
  return <Alert type="error" banner style={{ marginBottom: 8 }} message={detail} />
}
