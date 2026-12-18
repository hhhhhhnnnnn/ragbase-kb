/**
 * P4 deep-link identity helpers (p4-agents plan Task 8): pure functions for
 * the ?agent=<name> locked rendering — URL param parsing, the local welcome
 * line, and the identity tile monogram. ChatPage locks the agent picker,
 * renders the identity chip from GET /api/v1/agents/by-name, keeps the
 * ?agent= param across "New chat", and falls back to the generic chat with a
 * grey "原智能体已删除" hint when the definition is gone.
 */

export interface AgentIdentity {
  name: string
  description: string
}

/** The ?agent= deep-link name, or null. Blank counts as unspecified. */
export function agentParamFromLocation(href: string = typeof window === 'undefined' ? '' : window.location.href): string | null {
  try {
    const v = new URL(href).searchParams.get('agent')
    const t = v?.trim()
    return t ? t : null
  } catch {
    return null
  }
}

/** The agent-scoped greeting (local render; POST /welcome stays the generic chat's). */
export function welcomeFor(agent: AgentIdentity): string {
  return agent.description
    ? `我是 ${agent.name}，${agent.description}。有什么可以帮你？`
    : `我是 ${agent.name}。有什么可以帮你？`
}

/** Identity tile text: latin initials ("Research bot" → "RB"); CJK first two chars. */
export function agentMonogram(name: string): string {
  const words = name.split(/[\s_-]+/).filter(Boolean)
  const latin = words.length > 1 ? words[0][0] + words[1][0] : (words[0] ?? '?')[0]
  if (/^[A-Za-z]+$/.test(latin)) return latin.toUpperCase()
  return name.replace(/[\s_-]+/g, '').slice(0, 2) || '?'
}
