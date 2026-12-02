import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Alert,
  App,
  Button,
  Drawer,
  Empty,
  Form,
  Input,
  InputNumber,
  Popconfirm,
  Radio,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
} from 'antd'
import { useState } from 'react'
import { ApiError } from '../api/client'
import {
  createMcp,
  deleteMcp,
  listMcp,
  updateMcp,
  type McpConnection,
  type McpTransport,
} from '../api/mcp'
import KeyValueEditor from '../components/KeyValueEditor'

type FormValues = {
  server_name: string
  transport: McpTransport
  command?: string
  args?: string[]
  env?: Record<string, string>
  url?: string
  headers?: Record<string, string>
  cwd?: string
  timeout: number
  enabled: boolean
  description: string
}

const TRANSPORT_TAG: Record<McpTransport, string> = {
  stdio: 'geekblue',
  sse: 'cyan',
  streamable_http: 'purple',
}

function connectionSummary(r: McpConnection): string {
  if (r.transport === 'stdio') {
    const args = (r.args_json ?? []).join(' ')
    return [r.command, args].filter(Boolean).join(' ').slice(0, 60)
  }
  return r.url ?? ''
}

export default function McpPage() {
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [editing, setEditing] = useState<McpConnection | null>(null)
  const [creating, setCreating] = useState(false)
  const [serverError, setServerError] = useState<string | null>(null)
  const [form] = Form.useForm<FormValues>()
  const transport = Form.useWatch('transport', form)

  const list = useQuery({ queryKey: ['mcp'], queryFn: listMcp })
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['mcp'] })
  const onError = (err: unknown) =>
    message.error(err instanceof ApiError ? err.detail : String(err))

  function openCreate() {
    setEditing(null)
    setServerError(null)
    form.resetFields()
    form.setFieldsValue({
      transport: 'stdio',
      timeout: 30,
      enabled: true,
      description: '',
    })
    setCreating(true)
  }

  function openEdit(r: McpConnection) {
    setServerError(null)
    form.setFieldsValue({
      server_name: r.server_name,
      transport: r.transport,
      command: r.command ?? undefined,
      args: r.args_json ?? undefined,
      env: r.env_json ?? undefined,
      url: r.url ?? undefined,
      headers: r.headers_json ?? undefined,
      cwd: r.cwd ?? undefined,
      timeout: r.timeout,
      enabled: r.enabled,
      description: r.description ?? '',
    })
    setEditing(r)
  }

  async function submit(v: FormValues) {
    setServerError(null)
    const body = {
      command: v.command ?? null,
      args: v.args ?? null,
      env: v.env ?? null,
      url: v.url ?? null,
      headers: v.headers ?? null,
      cwd: v.cwd ?? null,
      timeout: v.timeout,
      enabled: v.enabled,
      description: v.description,
    }
    try {
      if (editing) {
        await updateMcp(editing.id, body) // 身份字段（server_name/transport）不提交
        message.success('已更新')
      } else {
        await createMcp({ ...body, server_name: v.server_name, transport: v.transport })
        message.success('已创建')
      }
      setEditing(null)
      setCreating(false)
      invalidate()
    } catch (err) {
      if (err instanceof ApiError && err.status === 422) {
        setServerError(err.detail) // 422 → 表单顶部（错误分层）
      } else {
        onError(err)
      }
    }
  }

  async function toggleEnabled(r: McpConnection, enabled: boolean) {
    try {
      await updateMcp(r.id, { enabled })
      invalidate()
    } catch (err) {
      onError(err)
      invalidate() // 失败回滚开关：重新拉取真实状态
    }
  }

  const deleteMutation = useMutation({
    mutationFn: (id: number) => deleteMcp(id),
    onSuccess: () => {
      invalidate()
      message.success('已删除')
    },
    onError,
  })

  return (
    <div style={{ padding: 24 }}>
      <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between' }}>
        <Typography.Title level={4} style={{ margin: 0 }}>
          MCP 连接
        </Typography.Title>
        <Button type="primary" onClick={openCreate}>
          ＋ 新建连接
        </Button>
      </div>
      <Table<McpConnection>
        rowKey="id"
        dataSource={list.data ?? []}
        loading={list.isLoading}
        pagination={false}
        locale={{
          emptyText: (
            <Empty description="还没有 MCP 连接——新建一个，让 Agent 获得外部工具能力" style={{ padding: 24 }}>
              <Button type="primary" onClick={openCreate}>＋ 新建连接</Button>
            </Empty>
          ),
        }}
        columns={[
          { title: '名称', dataIndex: 'server_name' },
          {
            title: '传输',
            dataIndex: 'transport',
            render: (t: McpTransport) => <Tag color={TRANSPORT_TAG[t]}>{t}</Tag>,
          },
          { title: '连接摘要', key: 'summary', render: (_, r) => <Typography.Text code className="mono">{connectionSummary(r)}</Typography.Text> },
          { title: '超时(s)', dataIndex: 'timeout', width: 90 },
          {
            title: '启用',
            key: 'enabled',
            render: (_, r) => <Switch checked={r.enabled} onChange={(v) => toggleEnabled(r, v)} />,
          },
          {
            title: '操作',
            key: 'ops',
            render: (_, r) => (
              <Space>
                <Button size="small" onClick={() => openEdit(r)}>
                  编辑
                </Button>
                <Popconfirm title="删除该连接配置？" onConfirm={() => deleteMutation.mutate(r.id)}>
                  <Button size="small" danger>
                    删除
                  </Button>
                </Popconfirm>
              </Space>
            ),
          },
        ]}
      />

      <Drawer
        title={editing ? `编辑：${editing.server_name}` : '新建 MCP 连接'}
        width={480}
        open={creating || editing !== null}
        onClose={() => {
          setCreating(false)
          setEditing(null)
        }}
        extra={
          <Button type="primary" onClick={() => form.submit()}>
            保存
          </Button>
        }
      >
        {serverError && (
          <Alert type="error" message={serverError} style={{ marginBottom: 16 }} closable onClose={() => setServerError(null)} />
        )}
        <Form form={form} layout="vertical" onFinish={submit}>
          <Form.Item
            name="server_name"
            label="名称"
            tooltip={editing ? '身份字段不可修改；如需更换请删除后重建' : '将拼进工具名 mcp_{name}_{tool}'}
            rules={[
              { required: true },
              { pattern: /^[A-Za-z0-9_-]{1,50}$/, message: '仅允许字母数字下划线连字符，最长 50' },
            ]}
          >
            <Input disabled={editing !== null} placeholder="如 filesystem" />
          </Form.Item>
          <Form.Item name="transport" label="传输方式" rules={[{ required: true }]}>
            <Radio.Group disabled={editing !== null}>
              <Radio.Button value="stdio">stdio</Radio.Button>
              <Radio.Button value="sse">sse</Radio.Button>
              <Radio.Button value="streamable_http">streamable_http</Radio.Button>
            </Radio.Group>
          </Form.Item>

          {transport === 'stdio' ? (
            <>
              <Form.Item
                name="command"
                label="command"
                rules={[{ required: true, message: 'stdio 传输必须提供 command' }]}
              >
                <Input placeholder="如 npx / python / uvx" />
              </Form.Item>
              <Form.Item name="args" label="args（回车添加，原样透传不截断）">
                <Select mode="tags" placeholder='如 -y @modelcontextprotocol/server-filesystem' open={false} />
              </Form.Item>
              <Form.Item name="env" label="env（原样透传，不合并系统环境变量）">
                <KeyValueEditor keyPlaceholder="如 NODE_ENV" />
              </Form.Item>
              <Form.Item name="cwd" label="cwd（可选）">
                <Input placeholder="工作目录" />
              </Form.Item>
            </>
          ) : (
            <>
              <Form.Item
                name="url"
                label="url"
                rules={[{ required: true, message: '该传输必须提供 url' }]}
              >
                <Input placeholder="https://example.com/mcp" />
              </Form.Item>
              <Form.Item name="headers" label="headers（可选）">
                <KeyValueEditor keyPlaceholder="如 Authorization" />
              </Form.Item>
            </>
          )}

          <Form.Item name="timeout" label="超时（秒）" rules={[{ required: true }]}>
            <InputNumber min={1} style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="enabled" label="启用" valuePropName="checked">
            <Switch />
          </Form.Item>
          <Form.Item name="description" label="描述（可选）">
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </Drawer>
    </div>
  )
}
