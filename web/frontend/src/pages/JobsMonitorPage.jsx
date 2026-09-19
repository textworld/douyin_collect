import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api.js'
import MonitorLayout from '../components/MonitorLayout.jsx'
import { showToast } from '../components/Toaster.jsx'

const KIND_ICON = { download: '⬇', fetch_meta: '🔗', transcribe: '🎤' }
const KIND_LABEL = { download: '视频下载', fetch_meta: '抓 metadata', transcribe: 'ASR 转写' }
const STATUS_ORDER = ['running', 'pending', 'done', 'failed']

function fmtDuration(ms) {
  if (ms == null) return '—'
  const s = ms / 1000
  if (s < 60) return `${s.toFixed(1)}s`
  const m = Math.floor(s / 60)
  const rs = Math.floor(s % 60)
  if (m < 60) return `${m}m ${rs}s`
  const h = Math.floor(m / 60)
  return `${h}h ${m % 60}m`
}

function relativeTime(iso) {
  if (!iso) return '—'
  const ms = Date.now() - new Date(iso).getTime()
  if (ms < 60_000) return `${Math.floor(ms / 1000)}s 前`
  if (ms < 3_600_000) return `${Math.floor(ms / 60_000)}m 前`
  if (ms < 86_400_000) return `${Math.floor(ms / 3_600_000)}h 前`
  return `${Math.floor(ms / 86_400_000)}d 前`
}

export default function JobsMonitorPage() {
  const [jobs, setJobs] = useState([])
  const [filter, setFilter] = useState('all')      // all / running / pending / done / failed
  const [autoRefresh, setAutoRefresh] = useState(true)
  const [expandedId, setExpandedId] = useState(null)
  const [expandedLogs, setExpandedLogs] = useState(null)
  const [logsLoading, setLogsLoading] = useState(false)
  const [tick, setTick] = useState(0)              // 用来重算"x 秒前"、running 实时耗时
  const tickRef = useRef(null)

  const load = useCallback(async () => {
    try {
      const data = await api.listJobs({ limit: 200 })
      setJobs(data)
    } catch (e) {
      // 不刷屏
    }
  }, [])

  // 自动轮询（2s）；展开日志时降频到 5s
  useEffect(() => {
    if (!autoRefresh) return
    const interval = expandedId ? 5000 : 2000
    const id = setInterval(load, interval)
    return () => clearInterval(id)
  }, [autoRefresh, expandedId, load])

  // 1s 心跳用于重算"已运行 x 秒"
  useEffect(() => {
    tickRef.current = setInterval(() => setTick(t => t + 1), 1000)
    return () => clearInterval(tickRef.current)
  }, [])

  useEffect(() => { load() }, [load])

  // 计数
  const counts = useMemo(() => {
    const c = { all: jobs.length, running: 0, pending: 0, done: 0, failed: 0 }
    for (const j of jobs) {
      if (c[j.status] !== undefined) c[j.status]++
    }
    return c
  }, [jobs])

  const filtered = useMemo(() => {
    if (filter === 'all') return jobs
    return jobs.filter(j => j.status === filter)
  }, [jobs, filter])

  const expandJob = async (id) => {
    if (expandedId === id) {
      setExpandedId(null)
      setExpandedLogs(null)
      return
    }
    setExpandedId(id)
    setLogsLoading(true)
    try {
      const logs = await api.getJobLogs(id)
      setExpandedLogs(logs)
    } catch (e) {
      setExpandedLogs([])
      showToast(e.message, 'error')
    } finally {
      setLogsLoading(false)
    }
  }

  const onRetry = async (id) => {
    try {
      const r = await api.retryJob(id)
      showToast(`已创建新任务 #${r.new_job_id}`, 'ok')
      load()
    } catch (e) {
      showToast(e.message, 'error')
    }
  }

  const onDelete = async (id) => {
    if (!confirm(`删除任务 #${id}？`)) return
    try {
      await api.deleteJob(id)
      showToast(`已删除 #${id}`, 'ok')
      if (expandedId === id) setExpandedId(null)
      load()
    } catch (e) {
      showToast(e.message, 'error')
    }
  }

  const copyLogs = () => {
    if (!expandedLogs) return
    const text = expandedLogs.map(l => `[${l.level}] ${l.ts}  ${l.message}`).join('\n')
    navigator.clipboard?.writeText(text)
    showToast(`已复制 ${expandedLogs.length} 行日志`, 'ok')
  }

  return (
    <MonitorLayout>
      <div className="monitor-header">
        <h3>Jobs ({counts.all})</h3>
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
          { key: 'running', label: `● 进行中 ${counts.running}` },
          { key: 'pending', label: `○ 等待 ${counts.pending}` },
          { key: 'done',    label: `✓ 完成 ${counts.done}` },
          { key: 'failed',  label: `✗ 失败 ${counts.failed}` },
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
          <div className="icon">📭</div>
          <div>{filter === 'all' ? '还没有任何任务' : `没有 ${filter} 状态的任务`}</div>
        </div>
      ) : (
        <div className="monitor-list">
          {filtered.map(j => (
            <JobRow
              key={j.id}
              job={j}
              expanded={expandedId === j.id}
              onClick={() => expandJob(j.id)}
              onRetry={() => onRetry(j.id)}
              onDelete={() => onDelete(j.id)}
              tick={tick}
            />
          ))}
          {expandedId && (
            <div className="monitor-log-panel">
              <div className="monitor-log-header">
                <strong>Logs for #{expandedId}</strong>
                <span className="muted" style={{ marginLeft: 8 }}>
                  {expandedLogs ? `${expandedLogs.length} 行` : '加载中...'}
                </span>
                <span className="spacer" />
                <button className="btn" onClick={copyLogs} disabled={!expandedLogs?.length}>
                  复制
                </button>
                <button className="btn ghost icon" onClick={() => setExpandedId(null)}>✕</button>
              </div>
              <div className="monitor-log-body">
                {logsLoading ? (
                  <div className="muted">加载日志…</div>
                ) : expandedLogs?.length ? (
                  expandedLogs.map(l => (
                    <div key={l.id} className={'log-line log-' + l.level}>
                      <span className="log-ts">{new Date(l.ts).toLocaleTimeString()}</span>
                      <span className="log-level">{l.level}</span>
                      <span className="log-msg">{l.message}</span>
                    </div>
                  ))
                ) : (
                  <div className="muted">暂无日志（可能 server 升级前的老 job）</div>
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </MonitorLayout>
  )
}

function JobRow({ job, expanded, onClick, onRetry, onDelete, tick }) {
  const icon = KIND_ICON[job.kind] || '?'
  const label = KIND_LABEL[job.kind] || job.kind
  const isRunning = job.status === 'running'
  // running 时本地计时：duration_ms 是上次轮询的值，加上 tick 的秒数近似得到当前耗时
  const dur = job.status === 'running'
    ? (job.duration_ms != null ? `已运行 ${fmtDuration(job.duration_ms + (tick * 1000) - (job.duration_ms % 1000))}` : '运行中…')
    : fmtDuration(job.duration_ms)
  const errShort = job.error && job.error.split('\n')[0].slice(0, 80)

  return (
    <div className={'monitor-row status-' + job.status + (expanded ? ' expanded' : '')}>
      <div className="monitor-row-main" onClick={onClick}>
        <span className="monitor-row-icon">{icon}</span>
        <span className="monitor-row-kind">{label}</span>
        <span className={'monitor-row-status status-' + job.status}>
          {job.status === 'done' && '✓ done'}
          {job.status === 'failed' && '✗ failed'}
          {job.status === 'running' && '● running'}
          {job.status === 'pending' && '○ pending'}
        </span>
        {isRunning && (
          <div className="monitor-row-progress">
            <div className="progress-bar" style={{ width: `${job.progress}%` }} />
          </div>
        )}
        <span className="monitor-row-dur">{dur}</span>
        <span className="monitor-row-bm muted">bm:{job.bookmark_id ?? '—'}</span>
        <span className="monitor-row-time muted">{relativeTime(job.created_at)}</span>
        {job.status === 'failed' && errShort && (
          <span className="monitor-row-err" title={job.error}>⚠ {errShort}</span>
        )}
      </div>
      <div className="monitor-row-actions">
        <span className="muted" style={{ fontSize: 11 }}>#{job.id}</span>
        {job.status === 'failed' && (
          <button className="btn ghost" onClick={onRetry} title="重试：复制成新 job 重新入队">↻ 重试</button>
        )}
        {(job.status === 'done' || job.status === 'failed') && (
          <button className="btn ghost danger" onClick={onDelete} title="删除">✕</button>
        )}
      </div>
    </div>
  )
}
