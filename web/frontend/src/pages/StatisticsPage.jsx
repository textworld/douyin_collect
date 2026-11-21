import { useCallback, useEffect, useState } from 'react'
import { api } from '../api.js'
import Sidebar from '../components/Sidebar.jsx'
import TopBar from '../components/TopBar.jsx'
import { showToast } from '../components/Toaster.jsx'
import { useSidebar } from '../contexts/SidebarContext.jsx'

/** 秒 → 「X 小时 Y 分」/「Y 分 Z 秒」 */
function fmtDuration(seconds) {
  if (!seconds) return '—'
  const h = Math.floor(seconds / 3600)
  const m = Math.floor((seconds % 3600) / 60)
  const s = Math.round(seconds % 60)
  if (h) return `${h} 小时 ${m} 分`
  if (m) return `${m} 分 ${s} 秒`
  return `${s} 秒`
}

/** 秒 → 「1:23:45」/「23:45」 */
function fmtClock(seconds) {
  if (!seconds) return '—'
  const h = Math.floor(seconds / 3600)
  const m = Math.floor((seconds % 3600) / 60)
  const s = Math.round(seconds % 60)
  const mm = String(m).padStart(2, '0')
  const ss = String(s).padStart(2, '0')
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`
}

function fmtSize(bytes) {
  if (!bytes) return '—'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let v = bytes
  let i = 0
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i++
  }
  return `${v.toFixed(v >= 100 || i === 0 ? 0 : 1)} ${units[i]}`
}

const TYPE_LABEL = { video: '视频', gallery: '图集', link: '链接', note: '笔记', image: '图片' }

export default function StatisticsPage() {
  const { counts, lists, tags, current, setCurrent, refreshMeta, createList, statusCounts, statusCountsType } = useSidebar()
  const [stats, setStats] = useState(null)
  const [loading, setLoading] = useState(true)
  const [menuOpen, setMenuOpen] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const s = await api.bookmarkStatistics({ top_n: 10 })
      setStats(s)
    } catch (e) {
      showToast(e.message, 'error')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { load() }, [load])

  const d = stats?.duration
  const maxBucket = Math.max(1, ...(stats?.buckets || []).map((b) => b.count))
  const maxMethod = Math.max(1, ...Object.values(stats?.by_method || {}).map((g) => g.count))
  const maxSource = Math.max(1, ...Object.values(stats?.by_source || {}).map((g) => g.count))
  const coverage = d ? Math.round(d.coverage * 100) : 0

  return (
    <div className="app">
      <Sidebar
        current={current}
        onSelect={setCurrent}
        counts={counts}
        statusCounts={statusCounts}
        statusCountsType={statusCountsType}
        lists={lists}
        tags={tags}
        onCreateList={createList}
        onRefresh={() => { load(); refreshMeta() }}
        open={menuOpen}
        onClose={() => setMenuOpen(false)}
        deactivateFilter
      />
      <TopBar onAdd={() => {}} onToggleMenu={() => setMenuOpen(o => !o)} />
      <main className="main">
        <div className="heading">
          <h1>统计</h1>
          <button className="btn ghost btn-sm" onClick={load}>↻ 刷新</button>
        </div>

        {loading && !stats ? (
          <div className="empty"><div className="icon">⏳</div>加载中...</div>
        ) : !stats ? (
          <div className="empty"><div className="icon">📭</div>暂无数据</div>
        ) : (
          <>
            {/* ── 概览卡片 ── */}
            <div className="stat-cards">
              <StatCard
                label="总书签"
                value={stats.counts.total}
                sub={Object.entries(stats.counts)
                  .filter(([k]) => k !== 'total')
                  .map(([k, v]) => `${TYPE_LABEL[k] || k} ${v}`)
                  .join(' · ')}
              />
              <StatCard
                label="视频总时长"
                value={fmtDuration(d?.total)}
                sub={d?.known ? `覆盖 ${d.known} 条（${coverage}%）` : '暂无时长数据'}
                accent
              />
              <StatCard
                label="平均时长"
                value={fmtDuration(d?.avg)}
                sub={`中位 ${fmtClock(d?.median)} · 最长 ${fmtClock(d?.max)}`}
              />
              <StatCard
                label="总体积"
                value={fmtSize(stats.size.total)}
                sub={`${stats.size.known} 条有体积数据`}
              />
            </div>

            {d && d.unknown > 0 && (
              <div className="stat-hint">
                ℹ️ 有 <b>{d.unknown}</b> 条书签还没有时长数据。时长来自抖音 aweme 元数据，
                跑一次「收藏同步」即可自动补齐（免费）；也可以用
                <code> python3 tools/backfill_duration.py </code> 批量回填。
              </div>
            )}

            <div className="stat-grid">
              {/* ── 时长分布 ── */}
              <section className="stat-panel">
                <h2>时长分布</h2>
                {stats.buckets.every((b) => b.count === 0) ? (
                  <div className="muted" style={{ fontSize: 12 }}>暂无时长数据</div>
                ) : (
                  stats.buckets.map((b) => (
                    <div key={b.label} className="bar-row">
                      <span className="bar-label">{b.label}</span>
                      <div className="bar-track">
                        <div className="bar-fill" style={{ width: `${(b.count / maxBucket) * 100}%` }} />
                      </div>
                      <span className="bar-value">{b.count}</span>
                    </div>
                  ))
                )}
              </section>

              {/* ── 按方式 / 来源 ── */}
              <section className="stat-panel">
                <h2>按解析方式</h2>
                {Object.entries(stats.by_method).map(([k, g]) => (
                  <div key={k} className="bar-row">
                    <span className="bar-label" title={k}>{k}</span>
                    <div className="bar-track">
                      <div className="bar-fill alt" style={{ width: `${(g.count / maxMethod) * 100}%` }} />
                    </div>
                    <span className="bar-value">{g.count} 条 / {fmtDuration(g.duration)}</span>
                  </div>
                ))}

                <h2 style={{ marginTop: 18 }}>按来源域名</h2>
                {Object.entries(stats.by_source).map(([k, g]) => (
                  <div key={k} className="bar-row">
                    <span className="bar-label" title={k}>{k}</span>
                    <div className="bar-track">
                      <div className="bar-fill alt" style={{ width: `${(g.count / maxSource) * 100}%` }} />
                    </div>
                    <span className="bar-value">{g.count} 条 / {fmtDuration(g.duration)}</span>
                  </div>
                ))}
              </section>
            </div>

            {/* ── 最长 Top N ── */}
            {stats.longest.length > 0 && (
              <section className="stat-panel">
                <h2>最长的视频</h2>
                <table className="stat-table">
                  <thead>
                    <tr>
                      <th style={{ width: 40 }}>#</th>
                      <th>标题</th>
                      <th style={{ width: 90 }}>时长</th>
                      <th style={{ width: 100 }}>体积</th>
                    </tr>
                  </thead>
                  <tbody>
                    {stats.longest.map((r, i) => (
                      <tr key={r.id}>
                        <td className="muted">{i + 1}</td>
                        <td className="truncate" title={r.title}>{r.title || '（无标题）'}</td>
                        <td>{fmtClock(r.duration)}</td>
                        <td className="muted">{fmtSize(r.size)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            )}
          </>
        )}
      </main>
    </div>
  )
}

function StatCard({ label, value, sub, accent }) {
  return (
    <div className={'stat-card' + (accent ? ' accent' : '')}>
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
      {sub && <div className="stat-sub">{sub}</div>}
    </div>
  )
}
