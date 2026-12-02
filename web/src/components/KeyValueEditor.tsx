import { Button, Input, Space } from 'antd'
import type { CSSProperties } from 'react'

/** key-value 编辑器（env / headers 用）；value 为 undefined 时表示「不设置」。 */
export default function KeyValueEditor({
  value,
  onChange,
  keyPlaceholder = 'KEY',
  valuePlaceholder = 'VALUE',
  style,
}: {
  value?: Record<string, string>
  onChange?: (v: Record<string, string> | undefined) => void
  keyPlaceholder?: string
  valuePlaceholder?: string
  style?: CSSProperties
}) {
  const entries = Object.entries(value ?? {})
  const emit = (next: Array<[string, string]>) =>
    onChange?.(next.length > 0 ? Object.fromEntries(next) : undefined)

  return (
    <div style={style}>
      {entries.map(([k, v], i) => (
        <Space.Compact key={i} style={{ display: 'flex', marginBottom: 4 }}>
          <Input
            style={{ width: '40%' }}
            placeholder={keyPlaceholder}
            value={k}
            onChange={(e) => {
              const next = [...entries]
              next[i] = [e.target.value, v]
              emit(next)
            }}
          />
          <Input
            style={{ width: '50%' }}
            placeholder={valuePlaceholder}
            value={v}
            onChange={(e) => {
              const next = [...entries]
              next[i] = [k, e.target.value]
              emit(next)
            }}
          />
          <Button
            onClick={() => emit(entries.filter((_, j) => j !== i))}
            aria-label="删除此行"
          >
            ✕
          </Button>
        </Space.Compact>
      ))}
      <Button type="dashed" block onClick={() => emit([...entries, ['', '']])}>
        ＋ 添加一行
      </Button>
    </div>
  )
}
