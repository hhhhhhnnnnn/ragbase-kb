import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  App,
  Button,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Space,
  Table,
  Tag,
  Typography,
  Upload,
} from 'antd'
import type { UploadProps } from 'antd'
import { useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { ApiError } from '../api/client'
import {
  deleteFile,
  listFiles,
  reingestFile,
  uploadFile,
  type KbFile,
} from '../api/files'
import {
  createKb,
  deleteKb,
  listKbs,
  rebuildKb,
  updateKbDescription,
  type Kb,
} from '../api/kb'

const STATUS_TAG: Record<string, { color: string; label: string }> = {
  pending: { color: 'default', label: '排队中' },
  running: { color: 'processing', label: '摄取中' },
  success: { color: 'success', label: '成功' },
  failed: { color: 'error', label: '失败' },
}

function statusTag(f: KbFile) {
  const s = STATUS_TAG[f.status] ?? { color: 'default', label: f.status }
  return f.status === 'failed' && f.error_msg ? (
    <Tag color={s.color} title={f.error_msg}>
      {s.label}
    </Tag>
  ) : (
    <Tag color={s.color}>{s.label}</Tag>
  )
}

export default function KbPage() {
  const { name } = useParams()
  return name ? <FilesView name={name} /> : <KbListView />
}

function KbListView() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [createOpen, setCreateOpen] = useState(false)
  const [editTarget, setEditTarget] = useState<Kb | null>(null)
  const [createForm] = Form.useForm()
  const [editForm] = Form.useForm()

  const kbs = useQuery({ queryKey: ['kb'], queryFn: listKbs })

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['kb'] })
  const onError = (err: unknown) =>
    message.error(err instanceof ApiError ? err.detail : String(err))

  const createMutation = useMutation({
    mutationFn: (v: { name: string; description?: string; embed_model: string }) => createKb(v),
    onSuccess: () => {
      setCreateOpen(false)
      createForm.resetFields()
      invalidate()
      message.success('知识库已创建')
    },
    onError,
  })
  const editMutation = useMutation({
    mutationFn: (v: { description: string }) =>
      updateKbDescription(editTarget!.name, v.description),
    onSuccess: () => {
      setEditTarget(null)
      invalidate()
      message.success('描述已更新')
    },
    onError,
  })
  const deleteMutation = useMutation({
    mutationFn: (kbName: string) => deleteKb(kbName),
    onSuccess: () => {
      invalidate()
      queryClient.invalidateQueries({ queryKey: ['conversations'] })
      message.success('已删除')
    },
    onError,
  })

  return (
    <div style={{ padding: 24 }}>
      <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between' }}>
        <Typography.Title level={4} style={{ margin: 0 }}>
          知识库
        </Typography.Title>
        <Button type="primary" onClick={() => setCreateOpen(true)}>
          ＋ 新建知识库
        </Button>
      </div>
      <Table<Kb>
        rowKey="id"
        dataSource={kbs.data ?? []}
        loading={kbs.isLoading}
        onRow={(r) => ({ onClick: () => navigate(`/kb/${encodeURIComponent(r.name)}`), style: { cursor: 'pointer' } })}        pagination={false}
        columns={[
          { title: '名称', dataIndex: 'name' },
          { title: '描述', dataIndex: 'description', ellipsis: true },
          { title: 'Embedding 模型', dataIndex: 'embed_model' },
          { title: '创建时间', dataIndex: 'create_time', render: (v) => v?.replace('T', ' ').slice(0, 19) },
          {
            title: '操作',
            key: 'ops',
            render: (_, r) => (
              <Space onClick={(e) => e.stopPropagation()}>
                <Button size="small" type="primary" ghost onClick={() => navigate(`/kb/${encodeURIComponent(r.name)}`)}>
                  管理文件
                </Button>
                <Button
                  size="small"
                  onClick={() => {
                    setEditTarget(r)
                    editForm.setFieldsValue({ description: r.description })
                  }}
                >
                  改描述
                </Button>
                <Popconfirm
                  title="删除知识库？"
                  description="将删除全部文件与向量，不可恢复。"
                  okButtonProps={{ danger: true }}
                  onConfirm={() => deleteMutation.mutate(r.name)}
                >
                  <Button size="small" danger>
                    删除
                  </Button>
                </Popconfirm>
              </Space>
            ),
          },
        ]}
      />

      <Modal
        title="新建知识库"
        open={createOpen}
        onCancel={() => setCreateOpen(false)}
        onOk={() => createForm.submit()}
        confirmLoading={createMutation.isPending}
      >
        <Form form={createForm} layout="vertical" onFinish={(v) => createMutation.mutate(v)}>
          <Form.Item
            name="name"
            label="名称"
            rules={[{ required: true }]}
            extra="字符/长度规则以后端校验为准（允许中文、字母、数字、_、-，≤100）"
          >
            <Input placeholder="如 samples" />
          </Form.Item>
          <Form.Item name="description" label="描述（可选）">
            <Input.TextArea rows={2} />
          </Form.Item>
          <Form.Item
            name="embed_model"
            label="Embedding 模型"
            rules={[{ required: true, message: '必填' }]}
            extra="展示用标签；当前生效模型见 config.yaml 的 embedding_model（重建会改写此值）"
          >
            <Input placeholder="bge-large-zh-v1.5" />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title={`修改描述：${editTarget?.name ?? ''}`}
        open={editTarget !== null}
        onCancel={() => setEditTarget(null)}
        onOk={() => editForm.submit()}
        confirmLoading={editMutation.isPending}
      >
        <Form form={editForm} layout="vertical" onFinish={(v) => editMutation.mutate(v)}>
          <Form.Item name="description" label="描述" rules={[{ required: true }]}>
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}

function FilesView({ name }: { name: string }) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [reingestTarget, setReingestTarget] = useState<KbFile | null>(null)
  const [reingestForm] = Form.useForm()
  const [rebuilding, setRebuilding] = useState(false)

  const files = useQuery({
    queryKey: ['files', name],
    queryFn: () => listFiles(name),
    // §9-5：存在 pending/running 行时 2s 轮询——同步摄取端点的进度反馈
    refetchInterval: (q) =>
      q.state.data?.some((f) => f.status === 'pending' || f.status === 'running')
        ? 2000
        : false,
  })

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['files', name] })
  const onError = (err: unknown) =>
    message.error(err instanceof ApiError ? err.detail : String(err))

  const uploadProps: UploadProps = {
    multiple: true,
    showUploadList: true,
    customRequest: ({ file, onSuccess, onError: onErr, onProgress }) => {
      uploadFile(name, file as File, (pct) => onProgress?.({ percent: pct }))
        .then((f) => {
          onSuccess?.(f)
          invalidate()
        })
        .catch((err: unknown) => {
          onErr?.(err as Error)
          message.error(err instanceof ApiError ? err.detail : String(err))
        })
    },
  }

  const reingestMutation = useMutation({
    mutationFn: (v: { chunk_size?: number; chunk_overlap?: number }) =>
      reingestFile(name, reingestTarget!.id, {
        chunk_size: v.chunk_size ?? undefined,
        chunk_overlap: v.chunk_overlap ?? undefined,
      }),
    onSuccess: () => {
      setReingestTarget(null)
      reingestForm.resetFields()
      invalidate()
      message.success('已重新摄取')
    },
    onError,
  })

  async function handleRebuild() {
    setRebuilding(true)
    try {
      const r = await rebuildKb(name)
      message.success(`整库重建完成，共 ${r.reingested} 个文件`)
      invalidate()
      queryClient.invalidateQueries({ queryKey: ['kb'] })
    } catch (err) {
      onError(err)
    } finally {
      setRebuilding(false)
    }
  }

  async function handleDeleteFile(fileId: number) {
    try {
      await deleteFile(name, fileId)
      invalidate()
      message.success('已删除')
    } catch (err) {
      onError(err)
    }
  }

  return (
    <div style={{ padding: 24 }}>
      <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between' }}>
        <Space>
          <Button onClick={() => navigate('/kb')}>← 返回</Button>
          <Typography.Title level={4} style={{ margin: 0 }}>
            {name}
          </Typography.Title>
        </Space>
        <Popconfirm
          title="整库重建？"
          description="全部文件重新分割重嵌，耗时与库大小成正比；kb.embed_model 将更新为当前生效模型。"
          okButtonProps={{ danger: true }}
          onConfirm={handleRebuild}
        >
          <Button danger loading={rebuilding}>
            整库重建
          </Button>
        </Popconfirm>
      </div>

      <Upload.Dragger {...uploadProps} style={{ marginBottom: 16 }}>
        <p style={{ margin: 8 }}>点击或拖拽上传（md / txt / pdf / docx / xlsx）</p>
      </Upload.Dragger>

      <Table<KbFile>
        rowKey="id"
        dataSource={files.data ?? []}
        loading={files.isLoading}
        pagination={false}
        columns={[
          { title: '文件名', dataIndex: 'filename',
            render: (v, f) => (
              <div>
                {v}
                {f.status === 'failed' && f.error_msg && (
                  <div style={{ color: 'var(--accent-text)', fontSize: 12, marginTop: 2 }}>
                    失败原因：{f.error_msg}
                  </div>
                )}
              </div>
            ) },
          { title: '状态', key: 'status', render: (_, f) => statusTag(f) },
          { title: '分块数', dataIndex: 'chunk_count' },
          { title: '上传时间', dataIndex: 'create_time', render: (v) => v?.replace('T', ' ').slice(0, 19) },
          {
            title: '操作',
            key: 'ops',
            render: (_, f) => (
              <Space>
                <Button
                  size="small"
                  onClick={() => {
                    setReingestTarget(f)
                    reingestForm.resetFields()
                  }}
                >
                  重新摄取
                </Button>
                <Popconfirm title="删除该文件及其向量？" onConfirm={() => handleDeleteFile(f.id)}>
                  <Button size="small" danger>
                    删除
                  </Button>
                </Popconfirm>
              </Space>
            ),
          },
        ]}
      />

      <Modal
        title={`重新摄取：${reingestTarget?.filename ?? ''}`}
        open={reingestTarget !== null}
        onCancel={() => setReingestTarget(null)}
        onOk={() => reingestForm.submit()}
        confirmLoading={reingestMutation.isPending}
      >
        <Form form={reingestForm} layout="vertical" onFinish={(v) => reingestMutation.mutate(v)}>
          <Form.Item name="chunk_size" label="chunk_size（可选）">
            <InputNumber min={1} style={{ width: '100%' }} placeholder="默认取配置" />
          </Form.Item>
          <Form.Item name="chunk_overlap" label="chunk_overlap（可选）">
            <InputNumber min={0} style={{ width: '100%' }} placeholder="默认取配置" />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}
