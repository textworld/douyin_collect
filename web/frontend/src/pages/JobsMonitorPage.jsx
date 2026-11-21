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

function fmtAbsoluteTime(iso) {
  // 返回 MM-DD HH:MM 格式的本地时间
  if (!iso) return '—'
  const d = new Date(iso)
  const pad = (n) => String(n).padStart(2, '0')
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

export default function JobsMonitorPage() {
  const [jobs, setJobs] = useState([])
  const [counts, setCounts] = useState({ all: 0, running: 0, pending: 0, done: 0, failed: 0 })
  const [filter, setFilter] = useState('all')      // all / running / pending / done / failed
  const [autoRefresh, setAutoRefresh] = useState(true)
  const [expandedId, setExpandedId] = useState(null)
  const [expandedLogs, setExpandedLogs] = useState(null)
  const [logsLoading, setLogsLoading] = useState(false)
  const [tick, setTick] = useState(0)              // 用来重算"x 秒前"、running 实时耗时
  const tickRef = useRef(null)

  const filterRef = useRef(filter)
  filterRef.current = filter

  const load = useCallback(async () => {
    try {
      // 根据当前 filter 选择 limit：
      //   done：拉多点（可能上千）；传 status=done 让后端智能提升 limit
      //   all/running/pending/failed：限 500
      const cur = filterRef.current
      const params = cur === 'done'
        ? { limit: 2000, status: 'done' }
        : { limit: 500 }
      const data = await api.listJobs(params)
      // 后端响应结构：{ jobs: [...], counts: {running, pending, done, failed, all} }
      // counts 反映全数据库状态（不限 limit），与当前分页的 jobs[] 不同
      if (data && Array.isArray(data.jobs)) {
        setJobs(data.jobs)
        if (data.counts) setCounts(data.counts)
      } else if (Array.isArray(data)) {
        // 后备兼容：如果后端直接返回数组（旧版本）
        setJobs(data)
      }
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

  // filter 变化时重新拉取：done 需要大 limit，传 status=done；
  // 其他 filter（all/running/pending/failed）也重拉以避免之前是 done filter 时返回的是 done-only。
  // 初始 mount 时 filter='all'，也跑一次。
  useEffect(() => {
    load()
  }, [filter, load])

  // 计数：现在来自后端的全数据库统计（不再是当前页面的）
  // 这里仅提供一个占位 useMemo 避免组件重渲染不传递
  // counts 来自后端 counts 字段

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

  // 展开时实时拿到 job 本身（含 full_error），不用等下次轮询
  const expandedJob = useMemo(
    () => jobs.find(j => j.id === expandedId) || null,
    [jobs, expandedId],
  )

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
        <BulkEnqueueUndownloadedButton onDone={(r) => {
          showToast(
            `已为 ${r.created} 个待下载视频创建下载任务${r.skipped_active ? `，跳过 ${r.skipped_active} 个已在进行中` : ''}${r.skipped_no_share ? `，跳过 ${r.skipped_no_share} 个无效书签` : ''}`,
            r.created > 0 ? 'ok' : 'info',
          )
          load()
        }} />
        {counts.pending > 0 && (
          <BulkCancelPendingButton onDone={(r) => {
            showToast(`已取消 ${r.cancelled} 个等待中的任务`, r.cancelled > 0 ? 'ok' : 'info')
            load()
          }} />
        )}
        {counts.failed > 0 && (
          <BulkRetryButton onDone={(r) => {
            showToast(
              `一键重试：创建 ${r.created} 个任务${r.skipped_active ? `，跳过 ${r.skipped_active} 个已在进行中` : ''}${r.skipped_missing ? `，跳过 ${r.skipped_missing} 个无效书签` : ''}`,
              r.created > 0 ? 'ok' : 'info',
            )
            load()
          }} />
        )}
        {counts.failed > 0 && (
          <BulkClearFailedButton onDone={(r) => {
            showToast(`已清理 ${r.deleted} 个失败 job`, 'ok')
            load()
          }} />
        )}
      </div>

      {filtered.length === 0 ? (
        <div className="empty" style={{ padding: 60 }}>
          <div className="icon">📭</div>
          <div>{filter === 'all' ? '还没有任何任务' : `没有 ${filter} 状态的任务`}</div>
        </div>
      ) : (
        <div className="monitor-list">
          {filtered.map(j => (
            <div key={j.id} className="monitor-row-wrap">
              <JobRow
                job={j}
                expanded={expandedId === j.id}
                onClick={() => expandJob(j.id)}
                onRetry={() => onRetry(j.id)}
                onDelete={() => onDelete(j.id)}
                tick={tick}
              />
              {/* 日志面板内联在展开的行下方，而不是列表底部 */}
              {expandedId === j.id && (
                <div className="monitor-log-panel">
                  <div className="monitor-log-header">
                    <strong>Logs for #{j.id}</strong>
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
                      <div className="muted">暂无 job_logs 行（可能是 server 升级前的老 job）</div>
                    )}
                    {/* 失败任务的完整错误默认展开（无需再点击），因为里面才是完整的
                       traceback / jiji262 输出。优先级高于“暂无日志”。 */}
                    {j.status === 'failed' && (
                      <details className="monitor-full-error" open>
                        <summary>
                          🐞 完整错误（traceback + 子进程输出）
                          {j.full_error
                            ? ` · ${j.full_error.length} 字`
                            : ' · 无 full_error（升级前创建的老 job）'}
                        </summary>
                        {j.full_error ? (
                          <pre>{j.full_error}</pre>
                        ) : (
                          <pre className="muted">该 job 创建于 schema v12 之前，没有 full_error。
可看顶上 error 行、到服务器日志查 worker 输出，
或重试一次（会重生成带 full_error 的新 job）。</pre>
                        )}
                      </details>
                    )}
                  </div>
                </div>
              )}
            </div>
          ))}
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
        <span
          className="monitor-row-time muted"
          title={job.created_at ? `创建于 ${job.created_at}（${relativeTime(job.created_at)}）` : ''}
        >
          {/* 失败状态：显示绝对时间以便判断创建时间
              其他状态：显示相对时间（“3m 前”） */}
          {job.status === 'failed'
            ? fmtAbsoluteTime(job.created_at)
            : relativeTime(job.created_at)}
        </span>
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


// ─── 一键重试所有失败 download job ────────────────────────────

function BulkRetryButton({ onDone }) {
  const [busy, setBusy] = useState(false)
  const handle = async () => {
    if (busy) return
    if (!confirm('重试所有失败的 download job？\n\n同 bookmark 会去重（每个书签只重试一次），已在进行中的会被跳过。')) return
    setBusy(true)
    try {
      const r = await api.retryAllFailedDownloads()
      onDone(r)
    } catch (e) {
      showToast(`一键重试失败：${e.message}`, 'error')
    } finally {
      setBusy(false)
    }
  }
  return (
    <button
      className="monitor-chip bulk-retry"
      onClick={handle}
      disabled={busy}
      title="一键重试所有失败的视频下载（强制用 jiji262）"
    >
      {busy ? '重试中…' : '↻ 一键重试所有失败'}
    </button>
  )
}

function BulkClearFailedButton({ onDone }) {
  const [busy, setBusy] = useState(false)
  const handle = async () => {
    if (busy) return
    if (!confirm('清空所有失败的 job 记录？\n\n包括 download / fetch_meta / transcribe 全部失败项。完成后不可恢复，请确认。')) return
    setBusy(true)
    try {
      const r = await api.clearFailedJobs()
      onDone(r)
    } catch (e) {
      showToast(`清理失败：${e.message}`, 'error')
    } finally {
      setBusy(false)
    }
  }
  return (
    <button
      className="monitor-chip bulk-clear"
      onClick={handle}
      disabled={busy}
      title="一键清空所有失败 job（不可恢复）"
    >
      {busy ? '清理中…' : '🧹 一键清空失败'}
    </button>
  )
}

function BulkEnqueueUndownloadedButton({ onDone }) {
  const [busy, setBusy] = useState(false)
  const handle = async () => {
    if (busy) return
    if (!confirm('为所有「待下载」的视频书签创建下载任务？\n\n「待下载」= oss_url 为空的 video。\n跳过已有正在下载的书签。已失败过的也会被重新入队（这是你手动触发的）。')) return
    setBusy(true)
    try {
      const r = await api.enqueueUndownloaded()
      onDone(r)
    } catch (e) {
      showToast(`入队失败：${e.message}`, 'error')
    } finally {
      setBusy(false)
    }
  }
  return (
    <button
      className="monitor-chip bulk-enqueue"
      onClick={handle}
      disabled={busy}
      title="为所有待下载（oss_url 为空）的视频书签创建下载任务（jiji262）"
    >
      {busy ? '入队中…' : '⬇ 一键下载所有待下载'}
    </button>
  )
}

function BulkCancelPendingButton({ onDone }) {
  const [busy, setBusy] = useState(false)
  const handle = async () => {
    if (busy) return
    if (!confirm('取消所有「等待中」的 job？\n\n正在运行（running）的不会被中断。\n被取消的 job 会变成 failed（error="用户取消"）。')) return
    setBusy(true)
    try {
      const r = await api.cancelAllPending()
      onDone(r)
    } catch (e) {
      showToast(`取消失败：${e.message}`, 'error')
    } finally {
      setBusy(false)
    }
  }
  return (
    <button
      className="monitor-chip bulk-cancel"
      onClick={handle}
      disabled={busy}
      title="一键取消所有 status='pending' 的 job（running 不动）"
    >
      {busy ? '取消中…' : '✕ 取消所有等待'}
    </button>
  )
}
