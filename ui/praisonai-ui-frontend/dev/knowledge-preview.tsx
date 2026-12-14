// 预览挂件：独立渲染上游 KnowledgePage 本体 + mock 数据（无外壳/无活流订阅）。
// 仅 dev 预览用（PG 切换后的管理页设计讨论），不参与构建。
import '../src/index.css'
import '../src/styles/pro.css'
import '../src/app-pages/app-pages.css'
import '../src/components/page/page.css'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { activateLayout, registerLayout } from '@/sdk/layouts'
import KnowledgePage from '../src/app-pages/knowledge/KnowledgePage'

// 最小布局注册：非 classic 的 layout id 让 inLayoutOnly 走 React 页而非 LegacyViewHost
registerLayout('preview', { title: 'Preview' }, ((props: { children?: unknown }) => props?.children ?? null) as never)
activateLayout('preview')

const page = { id: 'knowledge', title: 'Knowledge', kind: 'react', icon: '📚', group: 'Agent', order: 1, description: 'Knowledge base & RAG', source: 'builtin' }

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <KnowledgePage page={page} onBack={() => {}} />
  </StrictMode>,
)
