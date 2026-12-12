import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api.js'
import Sidebar from '../components/Sidebar.jsx'
import TopBar from '../components/TopBar.jsx'
import { showToast } from '../components/Toaster.jsx'
import { useSidebar } from '../contexts/SidebarContext.jsx'

const PAGE_SIZE = 30

/** 状态 tab 定义 */
const STATUS_TABS = [
  { key: 'all', label: '全部', cls: '' },
  { key: 'done', label: '已完成', cls: 'ok' },
  { key: 'pending', label: '转写中', cls: 'warn' },
  { key: 'failed', label: '失败', cls: 'err' },
  { key: 'none', label: '未转写', cls: 'none' },
]

const STATUS_BADGE = {
  done: { label: '已完成', cls: 'ok' },
  pending: { label: '转写中', cls: 'warn' },
  failed: { label: '失败', cls: 'err' },
  none: { label: '未转写', cls: 'none' },
}

const SORT_OPTIONS = [
  { key: 'created_desc', label: '收藏时间 ↓' },
  { key: 'created_asc', label: '收藏时间 ↑' },
  { key: 'updated_desc', label: '转写时间 ↓' },
  { key: 'updated_asc', label: '转写时间 ↑' },
  { key: 'duration_desc', label: '时长最长' },
]

/** 秒 → 「1:23:45」/「23:45」 */
function fmtClock(seconds) {
  if (!seconds && seconds !== 0) return '—'
  const h = Math.floor(seconds / 3600)
  const m = Math.floor((seconds % 3600) / 60)
  const s = Math.round(seconds % 60)
  const mm = String(m).padStart(2, '0')
  const ss = String(s).padStart(2, '0')
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`
}

function fmtDate(iso) {
  return iso ? iso.slice(0, 10) : '—'
}

export default function TranscriptsPage() {
  const { counts, lists, tags, current, setCurrent, refreshMeta, createList, statusCounts, statusCountsType } = useSidebar()
  const [data, setData] = useState({ items: [], total: 0, counts: { total: 0, done: 0, pending: 0, failed: 0, none: 0 } })
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [menuOpen, setMenuOpen] = useState(false)

  // 筛选
  const [status, setStatus] = useState('all')
  const [search, setSearch] = useState('')
  const [debouncedSearch, setDebouncedSearch] = useState('')
  const [sort, setSort] = useState('created_desc')

  // 展开详情
  const [openId, setOpenId] = useState(null)
  const [detail, setDetail] = useState(null)      // 当前展开项的文稿详情
  const [detailLoading, setDetailLoading] = useState(false)
  const [viewMode, setViewMode] = useState('text') // text | segments

  const searchTimer = useRef(null)
  useEffect(() => {
    clearTimeout(searchTimer.current)
    searchTimer.current = setTimeout(() => setDebouncedSearch(search.trim()), 300)
    return () => clearTimeout(searchTimer.current)
  }, [search])

  const load = useCallback(async (offset = 0) => {
    const append = offset > 0
    append ? setLoadingMore(true) : setLoading(true)
    try {
      const params = { limit: PAGE_SIZE, offset, sort }
      if (status !== 'all') params.status = status
      if (debouncedSearch) params.search = debouncedSearch
      const r = await api.listTranscripts(params)
      setData(prev => append
        ? { ...r, items: [...prev.items, ...r.items] }
        : r
      )
    } catch (e) {
      showToast(e.message, 'error')
    } finally {
      append ? setLoadingMore(false) : setLoading(false)
    }
  }, [status, debouncedSearch, sort])

  // 首次 + 筛选变化 → 从头加载
  useEffect(() => { load(0) }, [load])

  // 展开某一项 → 拉详情
  const toggleOpen = async (id) => {
    if (openId === id) {
      setOpenId(null)
      setDetail(null)
      return
    }
    setOpenId(id)
    setDetail(null)
    setViewMode('text')
    setDetailLoading(true)
    try {
      const r = await api.getTranscriptDetail(id)
      setDetail(r)
    } catch (e) {
      // 404（还没文稿）等：详情留 null，UI 会显示占位
      setDetail(null)
      if (!String(e.message).includes('没有文稿')) showToast(e.message, 'error')
    } finally {
      setDetailLoading(false)
    }
  }

  const copyText = async (text) => {
    if (!text) return
    try {
      await navigator.clipboard.writeText(text)
      showToast('已复制到剪贴板', 'ok')
    } catch {
      showToast('复制失败', 'error')
    }
  }

  const retryTranscribe = async (id, e) => {
    e.stopPropagation()
    try {
      await api.transcribe(id)
      showToast('已加入转写队列', 'ok')
      load(0)
    } catch (err) {
      showToast(err.message, 'error')
    }
  }

  const d = data.counts
  const hasMore = data.items.length < data.total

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
        onRefresh={() => { load(0); refreshMeta() }}
        open={menuOpen}
        onClose={() => setMenuOpen(false)}
        deactivateFilter
      />
      <TopBar onAdd={() => {}} onToggleMenu={() => setMenuOpen(o => !o)} />
      <main className="main">
        <div className="heading">
          <h1>文稿</h1>
          <button className="btn ghost btn-sm" onClick={() => load(0)}>↻ 刷新</button>
        </div>

        {/* ── 状态 tab ── */}
        <div className="tr-tabs">
          {STATUS_TABS.map(t => (
            <button
              key={t.key}
              className={'tr-tab' + (status === t.key ? ' active' : '')}
              onClick={() => setStatus(t.key)}
            >
              {t.label}
              <span className="tr-tab-count">{t.key === 'all' ? d.total : (d[t.key] || 0)}</span>
            </button>
          ))}
        </div>

        {/* ── 搜索 + 排序 ── */}
        <div className="tr-toolbar">
          <input
            className="tr-search"
            placeholder="搜索视频标题…"
            value={search}
            onChange={e => setSearch(e.target.value)}
          />
          <select className="tr-sort" value={sort} onChange={e => setSort(e.target.value)}>
            {SORT_OPTIONS.map(o => (
              <option key={o.key} value={o.key}>{o.label}</option>
            ))}
          </select>
        </div>

        {/* ── 列表 ── */}
        {loading ? (
          <div className="empty"><div className="icon">⏳</div>加载中...</div>
        ) : data.items.length === 0 ? (
          <div className="empty"><div className="icon">📄</div>没有符合条件的视频</div>
        ) : (
          <div className="tr-list">
            {data.items.map(item => {
              const badge = STATUS_BADGE[item.transcript_status || 'none']
              const open = openId === item.id
              return (
                <div key={item.id} className={'tr-item' + (open ? ' open' : '')}>
                  <div className="tr-item-head" onClick={() => toggleOpen(item.id)}>
                    <span className={'tr-status ' + badge.cls}>{badge.label}</span>
                    <span className="tr-title" title={item.title || ''}>{item.title || '(无标题)'}</span>
                    <span className="tr-meta-col">
                      {item.duration ? fmtClock(item.duration) : null}
                      {item.provider ? ` · ${item.provider}` : ''}
                    </span>
                    <span className="tr-date">{fmtDate(item.created_at)}</span>
                    <span className={'tr-arrow' + (open ? ' up' : '')}>▾</span>
                  </div>

                  {open && (
                    <div className="tr-detail" onClick={e => e.stopPropagation()}>
                      {detailLoading ? (
                        <div className="muted" style={{ padding: '12px 0' }}>加载文稿…</div>
                      ) : detail ? (
                        <>
                          <div className="tr-detail-bar">
                            <div className="tr-meta">
                              <span>🌐 {detail.provider || '—'}</span>
                              <span>🗣 {detail.language || 'auto'}</span>
                              <span>⏱ {fmtClock(detail.duration || item.duration)}</span>
                              <span>📅 {fmtDate(detail.created_at)}</span>
                              {detail.segments?.length > 0 && <span>📑 {detail.segments.length} 段</span>}
                            </div>
                            <div className="tr-actions">
                              {detail.segments?.length > 0 && (
                                <div className="tr-view-toggle">
                                  <button
                                    className={viewMode === 'text' ? 'active' : ''}
                                    onClick={() => setViewMode('text')}
                                  >全文</button>
                                  <button
                                    className={viewMode === 'segments' ? 'active' : ''}
                                    onClick={() => setViewMode('segments')}
                                  >分段</button>
                                </div>
                              )}
                              <button className="btn ghost btn-sm" onClick={() => copyText(viewMode === 'segments'
                                ? detail.segments.map(s => `[${fmtClock(s.start)}] ${s.text}`).join('\n')
                                : detail.text)}>复制</button>
                              <button className="btn ghost btn-sm" onClick={(e) => retryTranscribe(item.id, e)}>重新转写</button>
                            </div>
                          </div>

                          {viewMode === 'text' ? (
                            <pre className="tr-text">{detail.text || '(空)'}</pre>
                          ) : (
                            <div className="tr-segments">
                              {detail.segments.map((s, i) => (
                                <div key={i} className="tr-seg">
                                  <span className="time">{fmtClock(s.start)}</span>
                                  <span className="txt">{s.text}</span>
                                </div>
                              ))}
                            </div>
                          )}
                        </>
                      ) : (
                        <div className="muted" style={{ padding: '12px 0' }}>
                          暂无文稿内容
                          {item.transcript_status === 'failed' && (
                            <button className="btn btn-sm" style={{ marginLeft: 10 }}
                                    onClick={(e) => retryTranscribe(item.id, e)}>重试转写</button>
                          )}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        )}

        {hasMore && !loading && (
          <div style={{ textAlign: 'center', padding: '12px 0 24px' }}>
            <button className="btn ghost" disabled={loadingMore} onClick={() => load(data.items.length)}>
              {loadingMore ? '加载中…' : `加载更多（${data.items.length}/${data.total}）`}
            </button>
          </div>
        )}
      </main>
    </div>
  )
}
