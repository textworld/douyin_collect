import { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from '../api.js'
import Sidebar from '../components/Sidebar.jsx'
import TopBar from '../components/TopBar.jsx'
import BookmarkCard from '../components/BookmarkCard.jsx'
import BookmarkDetail from '../components/BookmarkDetail.jsx'
import AddBookmarkModal from '../components/AddBookmarkModal.jsx'
import { showToast } from '../components/Toaster.jsx'
import { useSidebar } from '../contexts/SidebarContext.jsx'

export default function HomePage() {
  const { counts, lists, tags, config, current, setCurrent, refreshMeta, createList } = useSidebar()
  const [search, setSearch] = useState('')
  const [bookmarks, setBookmarks] = useState([])
  const [jobs, setJobs] = useState([])
  const [view, setView] = useState(() => localStorage.getItem('dc-view') || 'grid')
  const [active, setActive] = useState(null)
  const [showAdd, setShowAdd] = useState(false)
  const [loading, setLoading] = useState(false)
  const [menuOpen, setMenuOpen] = useState(false)

  // 视图切换持久化
  useEffect(() => { localStorage.setItem('dc-view', view) }, [view])

  // 加载书签（filter 变化时）
  const refreshBookmarks = useCallback(async () => {
    setLoading(true)
    try {
      const params = { search: search || undefined }
      if (current.kind === 'type') params.type = current.value
      if (current.kind === 'list') params.list_id = current.value
      if (current.kind === 'tag') params.tag_id = current.value
      const list = await api.listBookmarks(params)
      setBookmarks(list)
    } catch (e) {
      showToast(e.message, 'error')
    } finally {
      setLoading(false)
    }
  }, [current, search])

  useEffect(() => { refreshBookmarks() }, [refreshBookmarks])

  // 轮询 jobs
  useEffect(() => {
    const tick = () => api.listJobs().then(setJobs).catch(() => {})
    tick()
    const id = setInterval(tick, 1500)
    return () => clearInterval(id)
  }, [])

  // jobs 状态变化时刷新书签（任务完成 → 封面/大小落库）
  useEffect(() => {
    const activeJobs = jobs.filter(j => j.status === 'done')
    if (activeJobs.length > 0) {
      refreshBookmarks()
      refreshMeta()
    }
  }, [jobs])  // eslint-disable-line

  // 派生：bookmark_id → 最新 job
  const jobMap = useMemo(() => {
    const m = {}
    for (const j of jobs) {
      if (!j.bookmark_id) continue
      if (j.status === 'running' || j.status === 'pending' || j.status === 'failed') {
        m[j.bookmark_id] = j
      } else if (!m[j.bookmark_id]) {
        m[j.bookmark_id] = j
      }
    }
    return m
  }, [jobs])

  // 新书签后回调（自动选中新书签所在的 list/tag）
  const onCreated = async (bm) => {
    refreshBookmarks()
    refreshMeta()
    setActive(bm)
  }

  // 当前 filter 标题
  const headingText = useMemo(() => {
    if (search) return `搜索：${search}`
    if (current.kind === 'all') return '全部'
    if (current.kind === 'type') return ({
      link: '链接', video: '视频', note: '笔记', image: '图片',
    })[current.value] || current.value
    if (current.kind === 'list') {
      const l = lists.find(x => x.id === current.value)
      return l ? `${l.icon} ${l.name}` : '列表'
    }
    if (current.kind === 'tag') {
      const t = tags.find(x => x.id === current.value)
      return t ? `#${t.name}` : '标签'
    }
    return '全部'
  }, [current, lists, tags, search])

  // ESC 关闭详情
  useEffect(() => {
    const h = (e) => { if (e.key === 'Escape') { setActive(null); setShowAdd(false) } }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [])

  return (
    <div className="app">
      <Sidebar
        current={current}
        onSelect={setCurrent}
        counts={counts}
        lists={lists}
        tags={tags}
        onCreateList={createList}
        onRefresh={() => { refreshBookmarks(); refreshMeta() }}
        open={menuOpen}
        onClose={() => setMenuOpen(false)}
      />
      <TopBar
        search={search}
        onSearch={setSearch}
        onAdd={() => setShowAdd(true)}
        view={view}
        onToggleView={() => setView(v => v === 'grid' ? 'list' : 'grid')}
        cdpAvailable={config?.cdp_available ?? false}
        config={config}
        onToggleMenu={() => setMenuOpen(o => !o)}
      />
      <main className="main">
        <div className="heading">
          <h1>{headingText}</h1>
          <span className="count">{bookmarks.length} 条</span>
        </div>

        {loading && bookmarks.length === 0 ? (
          <div className="empty"><div className="icon">⏳</div>加载中...</div>
        ) : bookmarks.length === 0 ? (
          <div className="empty">
            <div className="icon">📭</div>
            <div>还没有书签</div>
            <button className="btn primary" style={{ marginTop: 12 }} onClick={() => setShowAdd(true)}>
              + 添加第一个书签
            </button>
          </div>
        ) : view === 'grid' ? (
          <div className="grid">
            {bookmarks.map(b => (
              <BookmarkCard
                key={b.id}
                bookmark={b}
                onClick={setActive}
                job={jobMap[b.id]}
              />
            ))}
          </div>
        ) : (
          <ListView
            bookmarks={bookmarks}
            onClick={setActive}
            jobMap={jobMap}
          />
        )}
      </main>

      {active && (
        <BookmarkDetail
          bookmark={active}
          onClose={() => setActive(null)}
          onChange={(b) => { setActive(b); refreshBookmarks(); refreshMeta() }}
          onDelete={() => { setActive(null); refreshBookmarks(); refreshMeta() }}
          onNotify={(text, kind) => showToast(text, kind)}
        />
      )}

      {showAdd && (
        <AddBookmarkModal
          lists={lists}
          onClose={() => setShowAdd(false)}
          onCreated={onCreated}
          onNotify={(text, kind) => showToast(text, kind)}
        />
      )}
    </div>
  )
}

function ListView({ bookmarks, onClick, jobMap }) {
  return (
    <div className="list-view">
      {bookmarks.map(b => {
        const job = jobMap[b.id]
        const progress = job && (job.status === 'running' || job.status === 'pending') ? job.progress : null
        return (
          <div key={b.id} className="list-row" onClick={() => onClick(b)}>
            <div className="thumb-sm">
              {b.image_url ? <img src={b.image_url} alt="" /> :
                <span style={{ fontSize: 18 }}>
                  {b.type === 'video' ? '🎬' : b.type === 'note' ? '📝' : b.type === 'image' ? '🖼️' : '🔗'}
                </span>}
            </div>
            <div className="meta">
              <div className="title truncate">{b.title || b.url || '(无标题)'}</div>
              <div className="sub truncate">
                {b.source_domain && <span>{b.source_domain}</span>}
                {b.tags?.length > 0 && <span> · {b.tags.map(t => '#' + t.name).join(' ')}</span>}
              </div>
              {progress != null && (
                <div className="progress" style={{ marginTop: 4 }}>
                  <div className="progress-bar" style={{ width: `${progress}%` }} />
                </div>
              )}
            </div>
            <div className="right">
              <span>{new Date(b.created_at).toLocaleDateString()}</span>
              {b.content_size && <span>{Math.round(b.content_size / 1024 / 1024 * 10) / 10} MB</span>}
            </div>
          </div>
        )
      })}
    </div>
  )
}
