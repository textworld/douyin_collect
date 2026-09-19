import { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from '../api.js'
import MonitorLayout from '../components/MonitorLayout.jsx'
import { showToast } from '../components/Toaster.jsx'

function relativeTime(iso) {
  if (!iso) return '—'
  const ms = Date.now() - new Date(iso).getTime()
  if (ms < 60_000) return `${Math.floor(ms / 1000)}s 前`
  if (ms < 3_600_000) return `${Math.floor(ms / 60_000)}m 前`
  if (ms < 86_400_000) return `${Math.floor(ms / 3_600_000)}h 前`
  return `${Math.floor(ms / 86_400_000)}d 前`
}

function parseMeta(meta) {
  if (!meta) return null
  try {
    const o = JSON.parse(meta)
    if (typeof o === 'object' && o) return o
  } catch {}
  return null
}

const STATUS_LABEL = {
  claimed: '已领取',
  downloading: '下载中',
  uploaded: '已上传',
  pending: '等待中',
  failed: '失败',
}

export default function AgentsMonitorPage() {
  const [agents, setAgents] = useState([])
  const [filter, setFilter] = useState('all')
  const [autoRefresh, setAutoRefresh] = useState(true)
  const [, setTick] = useState(0)

  const load = useCallback(async () => {
    try {
      const data = await api.listAgents()
      setAgents(data)
    } catch {}
  }, [])

  useEffect(() => {
    if (!autoRefresh) return
    const id = setInterval(load, 3000)
    return () => clearInterval(id)
  }, [autoRefresh, load])

  useEffect(() => {
    const id = setInterval(() => setTick(t => t + 1), 1000)
    return () => clearInterval(id)
  }, [])

  useEffect(() => { load() }, [load])

  const counts = useMemo(() => {
    const c = { all: agents.length, online: 0, offline: 0 }
    for (const a of agents) (a.online ? c.online++ : c.offline++)
    return c
  }, [agents])

  const filtered = useMemo(() => {
    if (filter === 'all') return agents
    if (filter === 'online') return agents.filter(a => a.online)
    return agents.filter(a => !a.online)
  }, [agents, filter])

  const onDelete = async (id, name) => {
    if (!confirm(`删除 agent「${name}」？`)) return
    try {
      await api.deleteAgent(id)
      showToast(`已删除 ${name}`, 'ok')
      load()
    } catch (e) {
      showToast(e.message, 'error')
    }
  }

  return (
    <MonitorLayout>
      <div className="monitor-header">
        <h3>Agents ({counts.all})</h3>
        <div className="monitor-toolbar">
          <button
            className="btn"
            onClick={() => setAutoRefresh(a => !a)}
            title={autoRefresh ? '暂停自动刷新' : '恢复自动刷新'}
          >
            {autoRefresh ? '⏸ 暂停' : '▶ 继续'}
          </button>
          <button className="btn" onClick={load} title="立即刷新">↻</button>
        </div>
      </div>

      <div className="monitor-filters">
        {[
          { key: 'all',     label: `全部 ${counts.all}` },
          { key: 'online',  label: `● 在线 ${counts.online}` },
          { key: 'offline', label: `○ 离线 ${counts.offline}` },
        ].map(c => (
          <button
            key={c.key}
            className={'monitor-chip ' + (filter === c.key ? 'active' : '')}
            onClick={() => setFilter(c.key)}
          >
            {c.label}
          </button>
        ))}
      </div>

      {filtered.length === 0 ? (
        <div className="empty" style={{ padding: 60 }}>
          <div className="icon">🤖</div>
          <div>{filter === 'all' ? '还没有 agent 注册' : `没有${filter === 'online' ? '在线' : '离线'} agent`}</div>
          <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
            运行 <code>python3 -m agents.agent --server http://127.0.0.1:9700 --username textworld --password demo1234 --name my-laptop</code> 即可注册
          </div>
        </div>
      ) : (
        <div className="agent-list">
          {filtered.map(a => (
            <AgentCard key={a.id} agent={a} onDelete={() => onDelete(a.id, a.name)} />
          ))}
        </div>
      )}
    </MonitorLayout>
  )
}

function AgentCard({ agent, onDelete }) {
  const meta = parseMeta(agent.meta)
  return (
    <div className={'agent-card agent-' + (agent.online ? 'online' : 'offline')}>
      <div className="agent-card-header">
        <span className={'agent-dot ' + (agent.online ? 'online' : 'offline')}>
          {agent.online ? '●' : '○'}
        </span>
        <strong className="agent-name">{agent.name}</strong>
        <code className="agent-id muted">{agent.id}</code>
        <span className="spacer" />
        {agent.current_task_id && (
          <span className="agent-task-badge">
            {STATUS_LABEL[agent.current_task_status] || agent.current_task_status} #{agent.current_task_id}
          </span>
        )}
        <button className="btn ghost danger" onClick={onDelete} title="删除">✕</button>
      </div>
      <div className="agent-card-body">
        <div className="agent-field">
          <span className="field-label">心跳</span>
          <span>{relativeTime(agent.last_seen)}</span>
        </div>
        <div className="agent-field">
          <span className="field-label">注册时间</span>
          <span>{agent.created_at?.slice(0, 16).replace('T', ' ')}</span>
        </div>
        {meta && Object.keys(meta).length > 0 && (
          <div className="agent-field agent-meta">
            <span className="field-label">meta</span>
            <code>{JSON.stringify(meta)}</code>
          </div>
        )}
      </div>
    </div>
  )
}
