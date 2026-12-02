import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { App as AntApp, ConfigProvider, Tooltip } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { useEffect, useState } from 'react'
import ChatPage from './pages/ChatPage'
import KbPage from './pages/KbPage'
import McpPage from './pages/McpPage'
import AuthGate from './components/AuthGate'
import { getHealth } from './api/health'
import { antdTheme, applyTheme, getStoredTheme, type ThemeName } from './theme'

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // 4xx 是确定性失败（如会话不存在）——重试只会刷屏 toast；其余最多重试 1 次
      retry: (failureCount, error) => {
        const status = (error as { status?: number } | null)?.status
        if (typeof status === 'number' && status >= 400 && status < 500) return false
        return failureCount < 1
      },
    },
  },
})

const RAIL_ITEMS = [
  { key: 'chat', icon: '💬', path: '/chat' },
  { key: 'kb', icon: '📚', path: '/kb' },
  { key: 'mcp', icon: '🔌', path: '/mcp' },
]

const MENU_LABEL: Record<string, string> = { chat: '对话', kb: '知识库', mcp: 'MCP' }

function Rail({ themeName, onToggleTheme }: { themeName: ThemeName; onToggleTheme: () => void }) {
  const navigate = useNavigate()
  const location = useLocation()
  const section = '/' + (location.pathname.split('/')[1] || 'chat')
  const { data, isError } = useQuery({
    queryKey: ['health'],
    queryFn: getHealth,
    refetchInterval: 30_000,
    retry: 1,
  })
  const ok = !isError && data?.status === 'ok'
  return (
    <nav className="rail">
      <div className="logo" onClick={() => navigate('/chat')}>r</div>
      {RAIL_ITEMS.map((it) => (
        <Tooltip key={it.key} title={MENU_LABEL[it.key]} placement="right">
          <div
            role="button"
            aria-label={MENU_LABEL[it.key]}
            className={'rail-ic' + (section === it.path ? ' on' : '')}
            onClick={() => navigate(it.path)}
          >
            {it.icon}
          </div>
        </Tooltip>
      ))}
      <Tooltip title={themeName === 'dark' ? '切换到暖纸浅色' : '切换到工程深色'} placement="right">
        <button
          className="rail-theme"
          onClick={onToggleTheme}
          aria-label="toggle-theme"
        >
          {themeName === 'dark' ? '☀' : '🌙'}
        </button>
      </Tooltip>
      <Tooltip title={ok ? `后端在线 · ${data?.version ?? ''}` : '后端离线'} placement="right">
        <div className="rail-health">
          <span
            aria-label="backend-health"
            style={{
              display: 'inline-block',
              width: 8,
              height: 8,
              borderRadius: '50%',
              background: ok ? '#4a8f6d' : '#e5696f',
            }}
          />
        </div>
      </Tooltip>
    </nav>
  )
}

function Shell({ themeName, onToggleTheme }: { themeName: ThemeName; onToggleTheme: () => void }) {
  return (
    <div className="shell">
      <Rail themeName={themeName} onToggleTheme={onToggleTheme} />
      <div className="shell-main">
        <Routes>
          <Route path="/" element={<Navigate to="/chat" replace />} />
          <Route path="/chat" element={<ChatPage />} />
          <Route path="/chat/:id" element={<ChatPage />} />
          <Route path="/kb" element={<KbPage />} />
          <Route path="/kb/:name" element={<KbPage />} />
          <Route path="/mcp" element={<McpPage />} />
        </Routes>
      </div>
    </div>
  )
}

export function AppProviders() {
  const [themeName, setThemeName] = useState<ThemeName>(() => getStoredTheme())
  useEffect(() => {
    applyTheme(themeName)
  }, [themeName])
  return (
    <QueryClientProvider client={queryClient}>
      <ConfigProvider locale={zhCN} theme={antdTheme(themeName)}>
        <AntApp>
          <AuthGate />
          <BrowserRouter>
            <Shell
              themeName={themeName}
              onToggleTheme={() => setThemeName((n) => (n === 'dark' ? 'light' : 'dark'))}
            />
          </BrowserRouter>
        </AntApp>
      </ConfigProvider>
    </QueryClientProvider>
  )
}

export default function App() {
  return <AppProviders />
}
