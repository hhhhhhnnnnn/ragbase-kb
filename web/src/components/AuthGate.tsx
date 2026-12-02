/** M9 登录页：整页 B 分屏门户（浅色纸感，定稿 hybrid-light）。
 *  401 广播或无令牌进入 → 全屏登录；成功存 JWT → 全量重查。 */
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { login } from '../api/auth'
import { getStoredToken, setStoredToken } from '../api/client'

export default function AuthGate() {
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(() => !getStoredToken()) // 无令牌首次进入即登录页
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    const h = () => {
      setError('')
      if (!getStoredToken()) setOpen(true) // 有令牌的 401（过期）→ 清掉后同帧弹出
      else { localStorage.removeItem('ragbase-token'); setOpen(true) }
    }
    window.addEventListener('ragbase:unauthorized', h)
    return () => window.removeEventListener('ragbase:unauthorized', h)
  }, [])

  const submit = async () => {
    if (!username.trim() || !password || busy) return
    setBusy(true)
    setError('')
    try {
      const res = await login(username.trim(), password)
      setStoredToken(res.access_token)
      setOpen(false)
      queryClient.invalidateQueries() // 全量重查，新身份生效
    } catch (e) {
      setError((e as { detail?: string })?.detail ?? '登录失败')
    } finally {
      setBusy(false)
    }
  }

  if (!open) return null
  return (
    <div style={{
      position: 'fixed', inset: 0, zIndex: 1000, display: 'flex',
      background: '#faf7f2', fontFamily: '"Segoe UI", system-ui, sans-serif',
    }}>
      {/* 左：品牌区 40% */}
      <div style={{
        width: '40%', minWidth: 300, padding: 36, display: 'flex', flexDirection: 'column',
        justifyContent: 'space-between', borderRight: '1px solid #e7e2d8',
        background: '#f5f1e8',
      }}>
        <div style={{
          width: 44, height: 44, borderRadius: 12, background: '#7c83ff', color: '#fff',
          display: 'grid', placeItems: 'center', fontWeight: 700, fontSize: 20,
          boxShadow: '0 4px 14px #7c83ff55',
        }}>r</div>
        <h1 style={{ fontSize: 22, lineHeight: 1.4, fontWeight: 600, color: '#2b2a26' }}>
          把本地文档<br />变成<em style={{ color: '#4a51d6', fontStyle: 'normal' }}>可对话的知识</em>
        </h1>
        <div style={{ fontSize: 11, color: '#6f6659', display: 'grid', gap: 6 }}>
          <span><span style={{ color: '#3d8f6a' }}>●</span> 后端在线 · ragbase v0.1.0</span>
          <span>RAG / Agent / MCP · 单进程工程台</span>
        </div>
      </div>
      {/* 右：表单区 */}
      <div style={{ flex: 1, display: 'grid', placeItems: 'center' }}>
        <form
          style={{ width: 320, display: 'grid', gap: 16 }}
          onSubmit={(e) => { e.preventDefault(); submit() }}
        >
          <h2 style={{ fontSize: 17, color: '#2b2a26' }}>欢迎回来</h2>
          <p style={{ fontSize: 12, color: '#6f6659', marginTop: -10 }}>使用管理员分配的账号登录</p>
          <label style={{ fontSize: 11, color: '#6f6659' }}>用户名</label>
          <input
            value={username} onChange={(e) => setUsername(e.target.value)} autoFocus
            style={inputStyle}
          />
          <label style={{ fontSize: 11, color: '#6f6659' }}>密码</label>
          <input
            type="password" value={password} onChange={(e) => setPassword(e.target.value)}
            style={inputStyle}
          />
          {error && <span style={{ color: '#e5696f', fontSize: 12 }}>{error}</span>}
          <button type="submit" disabled={busy || !username.trim() || !password} style={{
            background: '#5b62e8', border: 'none', borderRadius: 8, height: 40,
            color: '#fff', fontWeight: 600, cursor: 'pointer', fontSize: 14,
          }}>
            {busy ? '登录中…' : '进入工程台'}
          </button>
          <span style={{ fontSize: 11, color: '#6f6659' }}>会话有效期 7 天 · 凭据仅存本机浏览器</span>
        </form>
      </div>
    </div>
  )
}

const inputStyle: React.CSSProperties = {
  width: '100%', background: '#fff', border: '1px solid #e7e2d8', borderRadius: 8,
  height: 40, padding: '0 12px', color: '#2b2a26', fontSize: 13, outline: 'none',
}
