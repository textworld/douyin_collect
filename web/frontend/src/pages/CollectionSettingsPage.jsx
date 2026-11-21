import { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from '../api.js'
import { showToast } from '../components/Toaster.jsx'

// ─── 状态映射（参考 monitor/jobs 视觉） ───────────────────

const RUN_STATES = {
  pending: { label: '排队中', icon: '⏳', color: 'dim' },
  running: { label: '同步中', icon: '↻', color: 'ok' },
  done:    { label: '完成',   icon: '✓', color: 'ok' },
  failed: { label: '失败',   icon: '✗', color: 'err' },
}

function runState(r) {
  return r.status in RUN_STATES ? r.status : 'pending'
}

function fmtDuration(ms) {
  if (ms == null) return '—'
  if (ms < 1000) return `${ms}ms`
  const s = Math.floor(ms / 1000)
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  return `${m}m${s % 60}s`
}

function fmtTime(iso) {
  if (!iso) return '—'
  try {
    const d = new Date(iso)
    return d.toLocaleString()
  } catch {
    return iso
  }
}

function fmtClockTime(iso) {
  if (!iso) return ''
  try {
    const d = new Date(iso)
    return d.toLocaleTimeString()
  } catch {
    return iso
  }
}

const LEVEL_STYLE = {
  info:  { color: 'var(--text)',        bg: 'transparent' },
  warn:  { color: '#d97706',            bg: 'rgba(217,119,6,0.08)' },
  error: { color: 'var(--err, #c33)',   bg: 'rgba(204,51,51,0.08)' },
}

const SOURCE_STYLE = {
  collection:         '#a855f7',
  tikhub:             '#3b82f6',
  jiji262_collect:    '#22c55e',
}

function LogLine({ line }) {
  const level = LEVEL_STYLE[line.level] ? line.level : 'info'
  const src = line.source || 'collection'
  const style = LEVEL_STYLE[level]
  return (
    <div
      style={{
        display: 'flex',
        gap: 8,
        fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
        fontSize: 11,
        lineHeight: 1.5,
        color: style.color,
        background: style.bg,
        padding: '1px 6px',
        borderRadius: 2,
        marginBottom: 1,
      }}
    >
      <span style={{ color: 'var(--text-faint)', flexShrink: 0, minWidth: 70 }}>
        {fmtClockTime(line.ts)}
      </span>
      <span
        style={{
          color: SOURCE_STYLE[src] || 'var(--text-faint)',
          fontWeight: 600,
          flexShrink: 0,
          minWidth: 92,
          textTransform: 'uppercase',
          fontSize: 10,
        }}
        title={src}
      >
        [{src}]
      </span>
      <span style={{ flex: 1, wordBreak: 'break-word' }}>{line.msg}</span>
    </div>
  )
}

function LogPanel({ lines, status, defaultOpen = false }) {
  const count = lines?.length || 0
  return (
    <details
      open={defaultOpen || status === 'running' || status === 'pending' || lines?.length > 0}
      style={{ marginTop: 6 }}
    >
      <summary
        className="muted"
        style={{ fontSize: 12, cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 6 }}
      >
        <span>实时日志</span>
        <span
          style={{
            padding: '1px 6px',
            borderRadius: 4,
            background: status === 'running' ? 'rgba(34,197,94,0.15)'
                       : status === 'failed' ? 'rgba(204,51,51,0.15)'
                       : 'var(--bg)',
            color: status === 'running' ? 'rgba(34,197,94,1)'
                 : status === 'failed' ? 'var(--err, #c33)'
                 : 'var(--text-faint)',
            fontSize: 11,
            fontWeight: 600,
          }}
        >
          {count} 条
          {status === 'running' && ' · 实时刷新中'}
        </span>
      </summary>
      <div
        style={{
          fontFamily: 'inherit',
          background: 'var(--bg)',
          padding: 6,
          borderRadius: 4,
          marginTop: 6,
          maxHeight: 320,
          overflow: 'auto',
          border: '1px solid var(--border)',
        }}
      >
        {count === 0 ? (
          <div className="muted" style={{ fontSize: 11, padding: 4 }}>
            {status === 'running' ? '等待 worker 输出…' : '没有日志输出。'}
          </div>
        ) : (
          lines.map((l, i) => <LogLine key={i} line={l} />)
        )}
      </div>
    </details>
  )
}

export default function CollectionSettingsPage() {
  const [status, setStatus] = useState(null)              // SecretStatus
  const [cookies, setCookies] = useState([])
  const [runs, setRuns] = useState([])

  // Cookie 表单
  const [editingId, setEditingId] = useState(null)
  const [label, setLabel] = useState('')
  const [cookieText, setCookieText] = useState('')

  // 同步参数
  const [syncCookieId, setSyncCookieId] = useState(null)
  const [maxPages, setMaxPages] = useState(5)
  const [countPerPage, setCountPerPage] = useState(20)
  const [startPage, setStartPage] = useState(1)
  const [syncMethod, setSyncMethod] = useState('tikhub')  // 默认走 tikhub（HTTP API，快）
  const [triggering, setTriggering] = useState(false)
  const [stoppingRuns, setStoppingRuns] = useState({})

  const [loading, setLoading] = useState(true)

  const loadAll = useCallback(async () => {
    try {
      setLoading(true)
      const [s, cs, rs] = await Promise.all([
        api.collectionStatus(),
        api.listCollectionCookies(),
        api.listCollectionSyncRuns(20),
      ])
      setStatus(s)
      setCookies(cs)
      setRuns(rs)
      if (!syncCookieId && cs.length > 0) setSyncCookieId(cs[0].id)
    } catch (e) {
      showToast(e.message, 'error')
    } finally {
      setLoading(false)
    }
  }, [syncCookieId])

  useEffect(() => { loadAll() }, [loadAll])

  // 自动刷新 running 状态的任务
  useEffect(() => {
    const hasRunning = runs.some(r => r.status === 'running' || r.status === 'pending')
    if (!hasRunning) return
    const id = setInterval(async () => {
      try {
        // 拉列表 + 拉每个 running 的详细（拿最新 log_lines）
        const rs = await api.listCollectionSyncRuns(20)
        const running = rs.filter(r => r.status === 'running' || r.status === 'pending')
        const fresh = await Promise.all(
          running.map(async r => {
            try {
              return await api.getCollectionSyncRun(r.id)
            } catch {
              return r
            }
          }),
        )
        // 合并：running 用 fresh，其他用列表版本
        const freshById = new Map(fresh.map(r => [r.id, r]))
        setRuns(rs.map(r => freshById.get(r.id) || r))
      } catch {}
    }, 2000)
    return () => clearInterval(id)
  }, [runs])

  const resetForm = () => {
    setEditingId(null)
    setLabel('')
    setCookieText('')
  }

  const saveCookie = async () => {
    if (!label.trim()) {
      showToast('label 不能为空', 'error')
      return
    }
    if (!cookieText.trim()) {
      showToast('cookie 不能为空', 'error')
      return
    }
    try {
      const body = { label: label.trim(), cookie: cookieText.trim() }
      if (editingId) {
        await api.updateCollectionCookie(editingId, body)
        showToast('Cookie 已更新', 'ok')
      } else {
        await api.createCollectionCookie(body)
        showToast('Cookie 已保存', 'ok')
      }
      resetForm()
      loadAll()
    } catch (e) {
      showToast(e.message, 'error')
    }
  }

  const editCookie = (c) => {
    setEditingId(c.id)
    setLabel(c.label)
    setCookieText('')    // 不回填密文（前端永远拿不到原文，只能覆盖更新）
  }

  const deleteCookie = async (c) => {
    if (!confirm(`确认删除「${c.label}」？相关的同步任务历史也会一并删除。`)) return
    try {
      await api.deleteCollectionCookie(c.id)
      showToast('已删除', 'ok')
      if (syncCookieId === c.id) setSyncCookieId(null)
      loadAll()
    } catch (e) {
      showToast(e.message, 'error')
    }
  }

  const triggerSync = async () => {
    if (!syncCookieId) {
      showToast('请先选择一个 Cookie', 'error')
      return
    }
    setTriggering(true)
    try {
      const r = await api.triggerCollectionSync({
        cookie_id: syncCookieId,
        max_pages: maxPages,
        count_per_page: countPerPage,
        start_page: startPage,
        method: syncMethod,
      })
      showToast(`同步任务已启动 (#${r.id})`, 'ok')
      loadAll()
    } catch (e) {
      showToast(e.message, 'error')
    } finally {
      setTriggering(false)
    }
  }

  const stopSync = async (runId) => {
    if (!window.confirm(`确定要停止同步任务 #${runId} 吗？`)) return
    setStoppingRuns(prev => ({ ...prev, [runId]: true }))
    try {
      await api.stopCollectionSyncRun(runId)
      showToast(`已发送停止信号 (#${runId})`, 'ok')
      loadAll()
    } catch (e) {
      showToast(e.message, 'error')
    } finally {
      setStoppingRuns(prev => ({ ...prev, [runId]: false }))
    }
  }

  // ─── 渲染 ────────────────────────────────────────────
  if (loading && !status) {
    return <div className="muted">加载中…</div>
  }

  return (
    <div className="settings-page">
      <h2 style={{ marginTop: 0 }}>⭐ 收藏同步</h2>

      {/* FERNET 状态 */}
      {status && !status.fernet_ready && (
        <div className="card" style={{ borderColor: 'var(--err, #c33)' }}>
          <div style={{ fontWeight: 600, marginBottom: 4 }}>加密模块不可用</div>
          <div className="muted" style={{ fontSize: 13 }}>
            FERNET_KEY 既没有通过环境变量设置，也没有自动生成的文件。
            请检查 <code>{status.fernet_key_file}</code> 的写入权限，
            或者在 .env 里设置 <code>FERNET_KEY=...</code> 后重启服务。
          </div>
        </div>
      )}

      {/* 如何获取 Cookie */}
      <CookieHelp />

      {/* Cookie 列表 + 表单 */}
      <section className="settings-section">
        <h3>已保存的 Cookie</h3>
        {cookies.length === 0 ? (
          <div className="muted">还没有保存任何 Cookie。先在下方添加。</div>
        ) : (
          <div className="card-list">
            {cookies.map(c => (
              <div key={c.id} className="card">
                <div className="card-row">
                  <div>
                    <div style={{ fontWeight: 600 }}>{c.label}</div>
                    <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                      {c.nickname && <span>昵称: {c.nickname} · </span>}
                      {c.cookie_masked} ({c.cookie_len} 字符)
                    </div>
                    <div className="muted" style={{ fontSize: 11, marginTop: 4 }}>
                      创建: {fmtTime(c.created_at)}
                      {c.last_sync && ` · 上次同步: ${fmtTime(c.last_sync)}`}
                    </div>
                  </div>
                  <div style={{ display: 'flex', gap: 6 }}>
                    <button className="btn-sm" onClick={() => editCookie(c)}>编辑</button>
                    <button className="btn-sm danger" onClick={() => deleteCookie(c)}>删除</button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}

        {/* 添加 / 编辑表单 */}
        <div className="card" style={{ marginTop: 12 }}>
          <h4 style={{ marginTop: 0 }}>
            {editingId ? `编辑 Cookie（#${editingId}）` : '添加新 Cookie'}
          </h4>
          <div className="form-row">
            <label>Label（用于区分多账号）</label>
            <input
              type="text"
              value={label}
              onChange={e => setLabel(e.target.value)}
              placeholder="主号 / 工作号 / 备用"
              maxLength={32}
            />
          </div>
          <div className="form-row">
            <label>
              Cookie 原文
              <span className="muted" style={{ marginLeft: 8 }}>
                （编辑模式下填入会覆盖原文；不填则保持原值）
              </span>
              <span className="muted" style={{ marginLeft: 8, fontSize: 11 }}>
                {cookieText.length} / 16384 字符
              </span>
            </label>
            <textarea
              value={cookieText}
              onChange={e => setCookieText(e.target.value)}
              placeholder="粘贴抖音网页版 Cookie 原文（含 odin_token / sid / uid_tt 等字段）"
              rows={5}
              maxLength={16384}
              style={{ fontFamily: 'monospace', fontSize: 12 }}
            />
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            <button className="btn" onClick={saveCookie} disabled={!status?.fernet_ready}>
              {editingId ? '更新' : '保存'}
            </button>
            {editingId && <button className="btn-sm" onClick={resetForm}>取消编辑</button>}
          </div>
        </div>
      </section>

      {/* 同步触发 */}
      <section className="settings-section">
        <h3>触发增量同步</h3>
        <div className="card">
          <div className="form-row">
            <label>选择 Cookie</label>
            <select
              value={syncCookieId || ''}
              onChange={e => setSyncCookieId(Number(e.target.value) || null)}
            >
              <option value="">-- 选择账号 --</option>
              {cookies.map(c => (
                <option key={c.id} value={c.id}>
                  {c.label}{c.nickname ? ` (${c.nickname})` : ''}
                </option>
              ))}
            </select>
          </div>
          <div style={{ display: 'flex', gap: 12 }}>
            <div className="form-row" style={{ flex: 1 }}>
              <label>翻页数（每页最多 50）</label>
              <input
                type="number"
                min={1}
                max={50}
                value={maxPages}
                onChange={e => setMaxPages(Number(e.target.value) || 1)}
              />
            </div>
            <div className="form-row" style={{ flex: 1 }}>
              <label>每页数量（1-50）</label>
              <input
                type="number"
                min={1}
                max={50}
                value={countPerPage}
                onChange={e => setCountPerPage(Number(e.target.value) || 1)}
              />
            </div>
          </div>
          <div className="form-row">
            <label>拉取方式</label>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <label style={{ flex: 1, display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                <input
                  type="radio"
                  name="sync-method"
                  value="tikhub"
                  checked={syncMethod === 'tikhub'}
                  onChange={() => setSyncMethod('tikhub')}
                />
                <span>
                  <strong>TikHub</strong>{' '}
                  <span className="muted" style={{ fontSize: 12 }}>（HTTP API；可能被限流）</span>
                </span>
              </label>
              <label style={{ flex: 1, display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                <input
                  type="radio"
                  name="sync-method"
                  value="jiji262"
                  checked={syncMethod === 'jiji262'}
                  onChange={() => setSyncMethod('jiji262')}
                />
                <span>
                  <strong>jiji262</strong>{' '}
                  <span className="muted" style={{ fontSize: 12 }}>（浏览器签名；对限流鲁棒）</span>
                </span>
              </label>
            </div>
          </div>
          <div className="form-row">
            <label>起始页（1-50，默认 1）</label>
            <input
              type="number"
              min={1}
              max={50}
              value={startPage}
              onChange={e => setStartPage(Number(e.target.value) || 1)}
            />
            <span className="muted" style={{ fontSize: 12, marginLeft: 8 }}>从第 N 页开始（断点续传用）</span>
          </div>
          <div className="muted" style={{ fontSize: 12, marginBottom: 8 }}>
            默认值：5 页 × 20 条 = 最多同步 100 个收藏。
            增量同步会跳过已存在的 aweme_id（按 share 字段里的 ID 去重），
            所以重复跑不会重复下载。
            <br />
            <strong>TikHub</strong> 走一次性 HTTP 翻页（页数 × 每页数量 = 上限），可能被限流。 <br />
            <strong>jiji262</strong> 走 douyin-downloader 的 collect 策略，拉全量收藏 + 每个自定义收藏夹，去重后只取未下载的。
          </div>
          <button
            className="btn primary"
            onClick={triggerSync}
            disabled={triggering || !syncCookieId || !status?.fernet_ready}
          >
            {triggering ? '启动中…' : '🚀 启动同步'}
          </button>
        </div>
      </section>

      {/* 同步任务历史 */}
      <section className="settings-section">
        <h3>同步任务历史</h3>
        {runs.length === 0 ? (
          <div className="muted">还没有同步任务。</div>
        ) : (
          <div className="card-list">
            {runs.map(r => {
              const state = RUN_STATES[runState(r)] || RUN_STATES.pending
              return (
                <div key={r.id} className="card">
                  <div className="card-row">
                    <div style={{ flex: 1 }}>
                      <div style={{ fontWeight: 600, display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <span style={{ color: `var(--${state.color})` }}>{state.icon}</span>
                        {' '}#{r.id} · {state.label}
                        {r.method && (
                          <span
                            style={{
                              marginLeft: 8, fontSize: 11, fontWeight: 400,
                              padding: '1px 6px', borderRadius: 4,
                              background: r.method === 'jiji262' ? 'rgba(34,197,94,0.15)' : 'rgba(59,130,246,0.15)',
                              color: r.method === 'jiji262' ? 'rgba(34,197,94,1)' : 'rgba(59,130,246,1)',
                            }}
                          >
                            {r.method === 'jiji262' ? 'jiji262 collect' : 'TikHub'}
                          </span>
                        )}
                        {(r.status === 'running' || r.status === 'pending') && (
                          <button
                            className="btn-sm danger"
                            onClick={() => stopSync(r.id)}
                            disabled={stoppingRuns[r.id]}
                            style={{ marginLeft: 'auto' }}
                          >
                            {stoppingRuns[r.id] ? '停止中…' : '停止'}
                          </button>
                        )}
                      </div>
                      <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                        cookie #{r.cookie_id} · 翻页 {r.max_pages}×{r.count_per_page}
                      </div>
                      <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                        新增 {r.new_count} · 跳过 {r.skipped_count} · 失败 {r.failed_count}
                        · 共看 {r.total_seen}
                      </div>
                      <div className="muted" style={{ fontSize: 11, marginTop: 4 }}>
                        创建 {fmtTime(r.created_at)}
                        {r.started_at && ` · 开始 ${fmtTime(r.started_at)}`}
                        {r.finished_at && ` · 结束 ${fmtTime(r.finished_at)}`}
                        {r.duration_ms != null && ` · 耗时 ${fmtDuration(r.duration_ms)}`}
                      </div>
                      {r.error && (
                        <div className="err" style={{ fontSize: 12, marginTop: 4 }}>
                          错误: {r.error}
                        </div>
                      )}
                      {r.logs && r.logs.length > 0 && (
                        <details style={{ marginTop: 6 }}>
                          <summary className="muted" style={{ fontSize: 12, cursor: 'pointer' }}>
                            查看 {r.logs.length} 页日志
                          </summary>
                          <div style={{
                            fontFamily: 'monospace', fontSize: 11,
                            background: 'var(--bg)', padding: 8, borderRadius: 4,
                            marginTop: 6, maxHeight: 300, overflow: 'auto',
                          }}>
                            {r.logs.map((log, i) => (
                              <div key={i} style={{ marginBottom: 4 }}>
                                第 {log.page} 页 · cursor={log.cursor_in}
                                → {log.next_cursor}
                                {' '}({log.count} 条)
                                {log.error && <span className="err"> · 错误: {log.error}</span>}
                              </div>
                            ))}
                          </div>
                        </details>
                      )}

                      {/* 实时 / 历史执行日志 */}
                      {(r.status === 'running' || r.status === 'pending' || (r.log_lines && r.log_lines.length > 0)) && (
                        <LogPanel lines={r.log_lines || []} status={r.status} />
                      )}
                    </div>
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </section>
    </div>
  )
}

// ─── 教学：怎么拿 Cookie ────────────────────────────────

function CookieHelp() {
  const [open, setOpen] = useState(false)
  return (
    <div className="card" style={{ marginBottom: 16 }}>
      <div
        onClick={() => setOpen(o => !o)}
        style={{ cursor: 'pointer', fontWeight: 600 }}
      >
        💡 怎么获取抖音网页版 Cookie？{open ? '▾' : '▸'}
      </div>
      {open && (
        <ol style={{ marginTop: 8, fontSize: 13, lineHeight: 1.7 }}>
          <li>用 Chrome / Edge 打开 <a href="https://www.douyin.com" target="_blank" rel="noreferrer">douyin.com</a> 并登录</li>
          <li>按 F12 打开 DevTools，切到 <strong>Network</strong> 标签</li>
          <li>勾选 "Preserve log"，刷新页面</li>
          <li>随便点一个请求，看右侧 <strong>Request Headers</strong> → <strong>Cookie</strong></li>
          <li>整段复制（从 <code>odin_token=...</code> 开始到末尾），粘到下方输入框</li>
          <li>
            ⚠️ Cookie 包含登录态，<strong>等同于账号密码</strong>。
            服务端会用 Fernet 对称加密存到 SQLite BLOB 里，但 FERNET_KEY
            也在同一台机器，所以自部署场景下请确保 DB 文件权限 600。
          </li>
        </ol>
      )}
    </div>
  )
}