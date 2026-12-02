/** M9 顶栏身份胶囊 + 退出 + admin 用户管理面板（浅色，样式对齐定稿 hybrid-light）。 */
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Button, Checkbox, Form, Input, Modal, Table, Tag, App } from 'antd'
import { useState } from 'react'
import { me } from '../api/auth'
import { createUser, listUsers, patchUser, type UserRow } from '../api/users'
import { getStoredToken } from '../api/client'

export default function UserChip() {
  const queryClient = useQueryClient()
  const hasToken = Boolean(getStoredToken())
  const [panelOpen, setPanelOpen] = useState(false)
  const meQ = useQuery({ queryKey: ['me'], queryFn: me, enabled: hasToken, retry: false })

  const logout = () => {
    localStorage.removeItem('ragbase-token')
    queryClient.clear() // 清缓存 → 查询重发 → 401 → 登录页弹出
    setPanelOpen(false)
  }
  if (!hasToken || meQ.isError) return null
  const isAdmin = meQ.data?.is_admin === true

  return (
    <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 10, fontSize: 12 }}>
      {isAdmin && (
        <Button size="small" ghost type="primary" onClick={() => setPanelOpen(true)}>👥 用户</Button>
      )}
      <span className="who" style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
        <span style={{ width: 7, height: 7, borderRadius: '50%', background: 'var(--ok, #3d8f6a)' }} />
        {meQ.data?.username ?? '…'}
      </span>
      <button className="out" onClick={logout}>退出</button>
      <UsersPanel open={panelOpen && isAdmin} onClose={() => setPanelOpen(false)} />
    </div>
  )
}

function UsersPanel({ open, onClose }: { open: boolean; onClose: () => void }) {
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [form] = Form.useForm()
  const [busy, setBusy] = useState(false)
  const usersQ = useQuery({ queryKey: ['users'], queryFn: listUsers, enabled: open })

  const reload = () => queryClient.invalidateQueries({ queryKey: ['users'] })
  const wrap = async (fn: () => Promise<unknown>, ok: string) => {
    setBusy(true)
    try { await fn(); message.success(ok); reload() }
    catch (e) { message.error((e as { detail?: string })?.detail ?? '操作失败') }
    finally { setBusy(false) }
  }

  return (
    <Modal title="用户管理" open={open} onCancel={onClose} footer={null} width={640} destroyOnClose>
      <Form layout="inline" style={{ marginBottom: 12 }}
        onFinish={(v) => wrap(async () => {
          await createUser(v.username, v.password, Boolean(v.is_admin))
          form.resetFields()
        }, '已创建')}>
        <Form.Item name="username" rules={[{ required: true, message: '填用户名' }]}>
          <Input placeholder="用户名" style={{ width: 140 }} />
        </Form.Item>
        <Form.Item name="password" rules={[{ required: true, message: '填密码' }]}>
          <Input.Password placeholder="密码" style={{ width: 160 }} />
        </Form.Item>
        <Form.Item name="is_admin" valuePropName="checked"><Checkbox>admin</Checkbox></Form.Item>
        <Button htmlType="submit" type="primary" size="small" loading={busy}>创建</Button>
      </Form>
      <Table<UserRow>
        size="small"
        loading={usersQ.isLoading}
        dataSource={usersQ.data ?? []}
        rowKey="id"
        pagination={false}
        columns={[
          { title: '用户名', dataIndex: 'username' },
          { title: '角色', dataIndex: 'is_admin', render: (v: boolean) => (v ? <Tag color="purple">admin</Tag> : <Tag>user</Tag>) },
          { title: '状态', dataIndex: 'disabled', render: (v: boolean) => (v ? <Tag color="red">已停用</Tag> : <Tag color="green">正常</Tag>) },
          {
            title: '操作',
            render: (_, u) => (
              <span style={{ display: 'flex', gap: 6 }}>
                <Button size="small" onClick={() => wrap(() => patchUser(u.id, { disabled: !u.disabled }), u.disabled ? '已启用' : '已停用')}>
                  {u.disabled ? '启用' : '停用'}
                </Button>
                <Button size="small" onClick={() => wrap(() => patchUser(u.id, { password: `rp-${u.id}-${Date.now() % 10000}` }), '密码已重置（请告知用户重新登录）')}>
                  重置密码
                </Button>
              </span>
            ),
          },
        ]}
      />
    </Modal>
  )
}
