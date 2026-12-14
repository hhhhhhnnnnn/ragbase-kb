import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  App,
  Empty,
  Form,
  Input,
  Modal,
  Popconfirm,
  Select,
  Tooltip,
  Typography,
} from 'antd'
import { MenuFoldOutlined, MenuUnfoldOutlined } from '@ant-design/icons'
import { useEffect, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { resumeChat, streamChat, type ChatMode } from '../api/chat'
import { ApiError } from '../api/client'
import {
  createConversation,
  deleteConversation,
  getMessages,
  listConversations,
  updateConversationBinding,
} from '../api/conversations'
import { listKbs } from '../api/kb'
import { listMcp } from '../api/mcp'
import { clearApproval, fromHistory, reduceEvent, type ChatMessage } from '../chat/model'
import { cidFromParam, isImeConfirmingEnter } from '../guards'
import MessageBubble from '../components/MessageBubble'
import ApprovalCard from '../components/ApprovalCard'
import UserChip from '../components/UserChip'

const MODES: ChatMode[] = ['rag', 'agent', 'agent_with_kb']

const MODE_HINT: Record<ChatMode, string> = {
  rag: '进模型前强制检索并注入引用',
  agent: '纯工具循环，不做检索',
  agent_with_kb: '检索作为工具，由模型自主调用',
}

export default function ChatPage() {
  const { id } = useParams()
  const cid = cidFromParam(id)
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { message } = App.useApp()

  const [mode, setMode] = useState<ChatMode>('agent_with_kb')
  const [input, setInput] = useState('')
  const [live, setLive] = useState<ChatMessage[] | null>(null)
  const [streaming, setStreaming] = useState(false)
  // M10b-5：待审轮状态（done{pending_approval:true} 后置位——保留含审批卡的 live，
  // 跳过 finally 的回填切历史；ref 供异步闭包读取）
  const [awaiting, setAwaiting] = useState(false)
  const awaitingRef = useRef(false)
  const [createOpen, setCreateOpen] = useState(false)
  const [bindOpen, setBindOpen] = useState(false)
  const [bindVal, setBindVal] = useState<string | null>(null)
  const [form] = Form.useForm()
  const abortRef = useRef<AbortController | null>(null)
  const sendGenRef = useRef(0)
  const bottomRef = useRef<HTMLDivElement>(null)
  // 两侧栏收起/展开（localStorage 记忆）
  const [panels, setPanels] = useState<{ list: boolean; ctx: boolean }>(() => {
    try {
      return { list: true, ctx: true, ...JSON.parse(localStorage.getItem('ragbase-panels') ?? '{}') }
    } catch {
      return { list: true, ctx: true }
    }
  })
  useEffect(() => {
    localStorage.setItem('ragbase-panels', JSON.stringify(panels))
  }, [panels])

  // Ctrl+Alt+B 切换会话栏（VS Code 式快捷键）
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if (e.ctrlKey && e.altKey && (e.key === 'b' || e.key === 'B')) {
        e.preventDefault()
        setPanels((p) => ({ ...p, list: !p.list }))
      }
    }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [])

  const convs = useQuery({ queryKey: ['conversations'], queryFn: listConversations })
  const kbs = useQuery({ queryKey: ['kb'], queryFn: listKbs })
  const mcp = useQuery({ queryKey: ['mcp'], queryFn: listMcp })
  const msgs = useQuery({
    queryKey: ['messages', cid],
    queryFn: () => getMessages(cid!),
    enabled: cid !== null,
  })

  useEffect(() => {
    // RF#3：切换会话/卸载组件 → 中断进行中的流，已收内容随 live 清空回退到落库历史
    abortRef.current?.abort()
    abortRef.current = null
    setLive(null)
    setStreaming(false)
    awaitingRef.current = false
    setAwaiting(false)
    return () => {
      abortRef.current?.abort()
    }
  }, [cid])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [live, msgs.data])

  const displayed = live ?? fromHistory(msgs.data ?? [])
  const lastAssistant = [...displayed].reverse().find((m) => m.role === 'assistant')
  const currentTitle = convs.data?.find((c) => c.id === cid)?.title
  // UX 走查 #1：最后一条是 user 且无回答 = 提问中断/未完成 → 显式提示 + 一键重填
  // M10b-5 例外：待审轮的 user 行是正常形态（回答在审批卡之后），不算未完成
  const unfinishedQuery =
    cid !== null && !streaming && !awaiting && displayed.length > 0 && displayed[displayed.length - 1].role === 'user'
      ? displayed[displayed.length - 1].content
      : null

  // M10b-5：chat 与 resume 共用同一份折叠管线（追加进当前 live 的最后一条消息）
  const foldIntoLive = (e: { event: string; data: unknown }) =>
    setLive((prev) => {
      if (!prev || prev.length === 0) return prev
      const next = [...prev]
      next[next.length - 1] = reduceEvent(next[next.length - 1], e)
      return next
    })

  async function handleSend() {
    const q = input.trim()
    if (!q || cid === null || streaming) return
    setInput('')
    setStreaming(true)
    awaitingRef.current = false
    setAwaiting(false)
    const gen = ++sendGenRef.current // 代际令牌：旧流的迟到收尾不得清掉新流的 live
    const controller = new AbortController()
    abortRef.current = controller
    setLive([...displayed, { role: 'user', content: q }, { role: 'assistant', content: '' }])
    try {
      await streamChat(
        { conversation_id: cid, query: q, mode },
        {
          signal: controller.signal,
          onEvent: (e) => {
            foldIntoLive(e)
            // M10b-5：待审收尾 → 置 awaiting：保留含审批卡的 live，跳过回填切历史
            if (
              e.event === 'done' &&
              (e.data as Record<string, unknown> | null)?.pending_approval === true
            ) {
              awaitingRef.current = true
              setAwaiting(true)
            }
          },
        },
      )
    } catch (err) {
      const aborted = err instanceof DOMException && err.name === 'AbortError'
      if (!aborted) {
        // 请求级失败（503 未配置 LLM、404 会话不存在等）→ 全局提示（错误分层）
        message.error(err instanceof ApiError ? err.detail : String(err))
        setLive((prev) => {
          if (!prev) return prev
          const last = prev[prev.length - 1]
          return last.content === '' && !last._done ? prev.slice(0, -1) : prev
        })
      }
    } finally {
      abortRef.current = null
      if (sendGenRef.current === gen) {
        setStreaming(false)
      }
      if (awaitingRef.current) {
        // 待审轮：不回填不切历史——审批卡留在流内等用户裁决（M10b-5）
        return
      }
      try {
        if (cid !== null) {
          // §9-2 回填：agent 模式 refs 仅落库不在流上——done 后重取消息补齐引用卡；
          // invalidateQueries 的 promise 在重取完成后才 resolve，随后才切回历史渲染
          await queryClient.invalidateQueries({ queryKey: ['messages', cid] })
          await queryClient.invalidateQueries({ queryKey: ['conversations'] })
        }
      } finally {
        // 重取窗口内又发起了新发送（gen 已变）→ 保留新流的 live
        if (sendGenRef.current === gen) {
          setLive(null)
        }
      }
    }
  }

  // M10b-5：审批裁决 → /chat/resume 续跑同一轮；事件折叠进同一条消息（单气泡）
  async function handleDecide(decision: 'approve' | 'reject') {
    if (cid === null || streaming || !awaitingRef.current) return
    setStreaming(true)
    const gen = ++sendGenRef.current
    const controller = new AbortController()
    abortRef.current = controller
    setLive((prev) =>
      prev ? [...prev.slice(0, -1), clearApproval(prev[prev.length - 1])] : prev,
    )
    try {
      await resumeChat(
        { conversation_id: cid, decision },
        {
          signal: controller.signal,
          onEvent: (e) => {
            foldIntoLive(e)
            // 终审 I-1：resume 后也可能再次暂停（二次审批）——与 chat 路径对称：
            // done(pending_approval) 时置位 awaiting，保留含新审批卡的 live
            if (
              e.event === 'done' &&
              (e.data as Record<string, unknown> | null)?.pending_approval === true
            ) {
              awaitingRef.current = true
              setAwaiting(true)
            }
          },
        },
      )
    } catch (err) {
      const aborted = err instanceof DOMException && err.name === 'AbortError'
      if (!aborted) {
        message.error(err instanceof ApiError ? err.detail : String(err))
        setLive((prev) => {
          if (!prev) return prev
          const last = prev[prev.length - 1]
          return last.content === '' && !last._done ? prev.slice(0, -1) : prev
        })
      }
    } finally {
      abortRef.current = null
      if (sendGenRef.current === gen) setStreaming(false)
      if (awaitingRef.current) {
        // 终审 I-1：二次审批暂停——保留含新审批卡的 live，跳过回填切历史
        // （与 handleSend 的待审分流完全对称；awaiting 复位留给下一次裁决）
        return
      }
      setAwaiting(false)
      try {
        if (cid !== null) {
          // resume 的 done 是正常完成 → 回填落库行，随后切回历史渲染
          await queryClient.invalidateQueries({ queryKey: ['messages', cid] })
          await queryClient.invalidateQueries({ queryKey: ['conversations'] })
        }
      } finally {
        if (sendGenRef.current === gen) {
          setLive(null)
        }
      }
    }
  }

  const createMutation = useMutation({
    mutationFn: (values: { title?: string; kb_name?: string | null }) =>
      createConversation({ title: values.title ?? '', kb_name: values.kb_name ?? null }),
    onSuccess: (conv) => {
      setCreateOpen(false)
      form.resetFields()
      queryClient.invalidateQueries({ queryKey: ['conversations'] })
      navigate(`/chat/${conv.id}`)
    },
    onError: (err) => message.error(err instanceof ApiError ? err.detail : String(err)),
  })

  const currentConv = convs.data?.find((c) => c.id === cid)
  const boundKbName = kbs.data?.find((k) => k.id === currentConv?.kb_id)?.name

  const bindMutation = useMutation({
    mutationFn: (kbName: string | null) => updateConversationBinding(cid!, kbName),
    onSuccess: () => {
      setBindOpen(false)
      queryClient.invalidateQueries({ queryKey: ['conversations'] })
      queryClient.invalidateQueries({ queryKey: ['messages', cid] })
      message.success('知识库绑定已更新，下一条提问生效')
    },
    onError: (err) => message.error(err instanceof ApiError ? err.detail : String(err)),
  })

  function handleDelete(convId: number) {
    deleteConversation(convId)
      .then(() => {
        queryClient.invalidateQueries({ queryKey: ['conversations'] })
        if (convId === cid) navigate('/chat')
      })
      .catch((err) => message.error(err instanceof ApiError ? err.detail : String(err)))
  }

  const mcpEnabled = (mcp.data ?? []).filter((m) => m.enabled).length

  return (
    <div className="chat-layout">
      {/* 栏 1：会话列表（Ctrl+Alt+B / 顶栏按钮切换） */}
      {panels.list && (
      <aside className="conv-list">
        <div className="cmdk">
          <span>搜索会话…</span>
          <kbd>⌘K</kbd>
        </div>
        <div
          className="li"
          style={{ color: 'var(--accent-soft)' }}
          onClick={() => setCreateOpen(true)}
        >
          <span>＋ 新建会话</span>
        </div>
        <div className="cap">会话</div>
        <div style={{ overflow: 'auto' }}>
          {(convs.data ?? []).map((c) => (
            <div
              key={c.id}
              className={'li' + (c.id === cid ? ' on' : '')}
              title={c.title || `会话 #${c.id}`}
              onClick={() => navigate(`/chat/${c.id}`)}
            >
              <span>{c.title || `会话 #${c.id}`}</span>
              <Popconfirm
                title="删除该会话及其全部消息？"
                onConfirm={() => handleDelete(c.id)}
                onCancel={(e) => e?.stopPropagation()}
              >
                <span
                  className="n"
                  onClick={(e) => e.stopPropagation()}
                  style={{ cursor: 'pointer' }}
                  title="删除"
                >
                  ✕
                </span>
              </Popconfirm>
            </div>
          ))}
        </div>
        <div style={{ marginTop: 'auto' }}>
          <div className="cap">状态</div>
          <div className="li">
            <span>后端在线 · v0.1.0</span>
          </div>
        </div>
      </aside>
      )}

      {/* 栏 2：聊天主区 */}
      <section className="chat-main">
        <div className="chat-top">
          <span className="crumb">
            会话 / <b>{cid !== null ? currentTitle || `会话 #${cid}` : '未选择'}</b>
          </span>
          {cid !== null && (
            <Tooltip title="点击变更绑定的知识库（下一条提问生效）">
              <span
                className="chip static"
                style={currentConv?.kb_id ? undefined : { color: 'var(--accent-soft)', borderColor: 'var(--accent-strong)' }}
                onClick={() => {
                  setBindVal(kbs.data?.find((k) => k.id === currentConv?.kb_id)?.name ?? null)
                  setBindOpen(true)
                }}
              >
                {boundKbName ? `📚 ${boundKbName}` : '📎 未绑定知识库'}
              </span>
            </Tooltip>
          )}
          <span style={{ flex: 1 }} />
          <UserChip />
          <span className="chip static">Shift+Enter 换行</span>
          <Tooltip title={`${panels.list ? '收起' : '展开'}会话栏 · Ctrl+Alt+B`}>
            <button
              className="top-toggle"
              aria-label="toggle conversations sidebar"
              onClick={() => setPanels((p) => ({ ...p, list: !p.list }))}
            >
              {panels.list ? <MenuFoldOutlined /> : <MenuUnfoldOutlined />}
            </button>
          </Tooltip>
          <Tooltip title={`${panels.ctx ? '收起' : '展开'}运行详情`}>
            <button
              className="top-toggle"
              aria-label="toggle context panel"
              style={{ transform: 'scaleX(-1)' }}
              onClick={() => setPanels((p) => ({ ...p, ctx: !p.ctx }))}
            >
              {panels.ctx ? <MenuFoldOutlined /> : <MenuUnfoldOutlined />}
            </button>
          </Tooltip>
        </div>
        <div className="chat-scroll">
          {unfinishedQuery && (
            <div className="unanswered">
              <span>上一条提问未完成（可能已中断，且尚未生成回答）</span>
              <button
                className="btn"
                onClick={() => {
                  setInput(unfinishedQuery)
                  // 聚焦输入框由 autoFocus 不可控——直接滚到底部输入区
                  bottomRef.current?.previousElementSibling?.scrollIntoView({ block: 'center' })
                }}
              >
                重新提问
              </button>
            </div>
          )}
          {displayed.length === 0 && (
            <Empty
              description={cid === null ? '先新建一个会话' : '发送第一个问题'}
              style={{ margin: 'auto' }}
            />
          )}
          {displayed.map((m, i) => (
            <MessageBubble
              key={i}
              message={m}
              streaming={streaming}
              isLast={i === displayed.length - 1 && m.role === 'assistant'}
            />
          ))}
          {awaiting && lastAssistant?.pendingApproval?.length ? (
            <ApprovalCard
              calls={lastAssistant.pendingApproval}
              busy={streaming}
              onDecide={handleDecide}
            />
          ) : null}
          <div ref={bottomRef} />
        </div>
        <div className={'composer' + (streaming ? ' streaming' : '')}>
          <div className="cbox">
            <Input.TextArea
              value={input}
              variant="borderless"
              autoSize={{ minRows: 1, maxRows: 5 }}
              placeholder={cid === null ? '先选择或新建会话' : awaiting ? '等待审批裁决…' : '给 ragbase 发送消息，Enter 发送（Shift+Enter 换行）'}
              disabled={cid === null || awaiting}
              onPressEnter={(e) => {
                if (e.shiftKey) return
                e.preventDefault()
                // IME 组字确认回车不发送（isComposing + Safari keyCode 229 乱序兜底）
                if (isImeConfirmingEnter(e.nativeEvent)) return
                handleSend()
              }}
              onChange={(e) => setInput(e.target.value)}
            />
            <div className="composer-bar">
              <div className="pills">
                {MODES.map((m) => (
                  <span
                    key={m}
                    className={'pill' + (mode === m ? ' on' : '')}
                    title={MODE_HINT[m] + '（作用于当前会话）'}
                    onClick={() => setMode(m)}
                  >
                    {m}
                  </span>
                ))}
              </div>
              <button
                className="send-round"
                onClick={handleSend}
                disabled={cid === null || streaming || awaiting || !input.trim()}
                aria-label="发送"
                title={streaming ? '生成中…' : awaiting ? '等待审批裁决…' : '发送'}
              >
                ↑
              </button>
            </div>
          </div>
        </div>
      </section>

      {/* 栏 3：运行详情（顶栏按钮切换） */}
      {panels.ctx && (
        <aside className="ctx-panel">
          <h4>本次运行</h4>
        <div className="kv">
          <div className="r"><span className="k">模式</span><span className="v">{mode}</span></div>
          <div className="r">
            <span className="k">工具调用</span>
            <span className="v dim">{lastAssistant?.toolCalls?.length ?? 0}</span>
          </div>
          <div className="r">
            <span className="k">引用</span>
            <span className="v dim">{lastAssistant?.refs?.length ?? 0} 项</span>
          </div>
          <div className="r">
            <span className="k">状态</span>
            <span className="v dim">{streaming ? '流式中' : lastAssistant?._done ? '已完成' : '—'}</span>
          </div>
        </div>
        <h4>引用来源</h4>
        {lastAssistant?.refs?.length
          ? lastAssistant.refs.map((r, i) => (
              <div key={i} id={`ref-${i + 1}`} className="ref-row">
                <b>[{i + 1}] {r.filename}</b>
                <span className="s">{r.score != null ? r.score.toFixed(3) : ''}</span>
                <br />
                {r.title || '未命名片段'}
              </div>
            ))
          : <div className="ref-row">本轮无引用</div>}
        <h4>MCP 连接</h4>
        <div className="kv">
          <div className="r"><span className="k">启用</span><span className="v dim">{mcpEnabled} 个</span></div>
        </div>
        </aside>
      )}

      <Modal
        title="新建会话"
        open={createOpen}
        onCancel={() => setCreateOpen(false)}
        onOk={() => form.submit()}
        confirmLoading={createMutation.isPending}
      >
        <Form form={form} layout="vertical" onFinish={(v) => createMutation.mutate(v)}>
          <Form.Item name="title" label="标题（可选）">
            <Input placeholder="留空显示为 会话 #id" />
          </Form.Item>
          <Form.Item name="kb_name" label="绑定知识库（可选）">
            <Select
              allowClear
              placeholder="不绑定 = 纯对话会话"
              loading={kbs.isLoading}
              options={(kbs.data ?? []).map((k) => ({ label: k.name, value: k.name }))}
            />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title="绑定知识库"
        open={bindOpen}
        onCancel={() => setBindOpen(false)}
        onOk={() => bindMutation.mutate(bindVal)}
        confirmLoading={bindMutation.isPending}
        okText="保存"
      >
        <Typography.Text type="secondary" style={{ display: 'block', marginBottom: 12 }}>
          变更后从下一条提问开始生效（rag / agent_with_kb 模式检索使用）。
        </Typography.Text>
        <Select
          style={{ width: '100%' }}
          allowClear
          placeholder="选择知识库；清空 = 解绑（纯对话）"
          loading={kbs.isLoading}
          value={bindVal}
          onChange={(v) => setBindVal(v ?? null)}
          options={(kbs.data ?? []).map((k) => ({ label: k.name, value: k.name }))}
        />
      </Modal>
    </div>
  )
}
