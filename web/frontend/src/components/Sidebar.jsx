import { useEffect, useState } from 'react'
import { NavLink, useLocation } from 'react-router-dom'
import { api } from '../api.js'

const TYPE_ICONS = {
  all: '📚',
  link: '🔗',
  video: '🎬',
  note: '📝',
  image: '🖼️',
  gallery: '🖼️',
}

export default function Sidebar({
  current, onSelect, counts, statusCounts, statusCountsType,
  lists, tags, onCreateList, onRefresh, open, onClose, deactivateFilter,
}) {
  const [showNewList, setShowNewList] = useState(false)
  const [newListName, setNewListName] = useState('')

  // 选中项目后自动关闭（手机端）
  const handleSelect = (sel) => {
    onSelect(sel)
    onClose?.()
  }

  // 在 Settings/monitor 页传入 deactivateFilter=true，高亮全部隐藏（filter 状态仍然跨页面保留）
  const activeAll = deactivateFilter ? false : current?.kind === 'all'
  const activeType = (t) => deactivateFilter ? false : (current?.kind === 'type' && current.value === t)
  const activeList = (l) => deactivateFilter ? false : (current?.kind === 'list' && current.value === l)
  const activeTag = (t) => deactivateFilter ? false : (current?.kind === 'tag' && current.value === t)
  const activeStatus = (s) => deactivateFilter ? false :
    (current?.kind === 'type' && current.status === s)

  // 当前是否在视频/图集模式下：是 → 显示「下载状态」section
  const inMediaType = !deactivateFilter &&
    current?.kind === 'type' && (current.value === 'video' || current.value === 'gallery')

  const STATUS_ITEMS = [
    { key: 'cloud',       label: '已上云',    icon: '☁️', cls: 'status-cloud' },
    { key: 'local',       label: '已下载',    icon: '📥', cls: 'status-local' },
    { key: 'downloading', label: '下载中',    icon: '⏳', cls: 'status-downloading' },
    { key: 'failed',      label: '下载失败',  icon: '✕', cls: 'status-failed' },
    { key: 'pending',     label: '待下载',    icon: '·',  cls: 'status-pending' },
  ]

  const submit = async () => {
    if (!newListName.trim()) return
    await onCreateList(newListName.trim())
    setNewListName('')
    setShowNewList(false)
  }

  return (
    <>
      <div
        className={'sidebar-backdrop' + (open ? ' open' : '')}
        onClick={onClose}
        aria-hidden="true"
      />
      <aside className={'sidebar' + (open ? ' open' : '')}>
      <div className="brand">
        <span className="logo">🎬</span>
        <span>拾光</span>
      </div>

      <div className="scroll">
        {/* 主导航 */}
        <div className="section">
          <div
            className={'item' + (activeAll ? ' active' : '')}
            onClick={() => handleSelect({ kind: 'all' })}
          >
            <span className="icon">{TYPE_ICONS.all}</span>
            <span className="label">全部</span>
            <span className="count">{counts.total || 0}</span>
          </div>
        </div>

        {/* 类型 */}
        <div className="section">
          <div className="section-title">类型</div>
          {[
            { key: 'link', label: '链接', icon: TYPE_ICONS.link },
            { key: 'video', label: '视频', icon: TYPE_ICONS.video },
            { key: 'gallery', label: '图集', icon: TYPE_ICONS.gallery },
            { key: 'note', label: '笔记', icon: TYPE_ICONS.note },
            { key: 'image', label: '图片', icon: TYPE_ICONS.image },
          ].map(t => (
            <div
              key={t.key}
              className={'item' + (activeType(t.key) ? ' active' : '')}
              onClick={() => handleSelect({ kind: 'type', value: t.key })}
            >
              <span className="icon">{t.icon}</span>
              <span className="label">{t.label}</span>
              <span className="count">{counts[t.key] || 0}</span>
            </div>
          ))}
        </div>

        {/* 下载状态（仅视频/图集模式下显示） */}
        {inMediaType && (
          <div className="section">
            <div className="section-title">
              <span>下载状态</span>
              {current.status && (
                <button
                  className="add-btn"
                  title="清除状态筛选"
                  onClick={() => onSelect({ kind: 'type', value: current.value })}
                >×</button>
              )}
            </div>
            {STATUS_ITEMS.map(s => (
              <div
                key={s.key}
                className={'item status-item ' + (activeStatus(s.key) ? 'active' : '')}
                onClick={() => {
                  if (activeStatus(s.key)) {
                    onSelect({ kind: 'type', value: current.value })
                  } else {
                    onSelect({ kind: 'type', value: current.value, status: s.key })
                  }
                  onClose?.()
                }}
              >
                <span className={'status-badge ' + s.cls} style={{ position: 'static', minWidth: 40, justifyContent: 'center' }}>{s.icon}</span>
                <span className="label">{s.label}</span>
                <span className="count">{(statusCounts && statusCountsType === current.value) ? (statusCounts[s.key] || 0) : 0}</span>
              </div>
            ))}
          </div>
        )}

        {/* 列表 */}
        <div className="section">
          <div className="section-title">
            <span>列表</span>
            <button className="add-btn" title="新建列表" onClick={() => setShowNewList(s => !s)}>+</button>
          </div>
          {showNewList && (
            <div style={{ padding: '4px 6px 8px' }}>
              <input
                autoFocus
                value={newListName}
                onChange={e => setNewListName(e.target.value)}
                onKeyDown={e => {
                  if (e.key === 'Enter') submit()
                  if (e.key === 'Escape') { setShowNewList(false); setNewListName('') }
                }}
                placeholder="列表名..."
                style={{ width: '100%', fontSize: 12 }}
              />
            </div>
          )}
          {lists.length === 0 && !showNewList && (
            <div style={{ padding: '4px 10px', color: 'var(--text-faint)', fontSize: 12 }}>
              还没有列表
            </div>
          )}
          {lists.map(l => (
            <div
              key={l.id}
              className={'item' + (activeList(l.id) ? ' active' : '')}
              onClick={() => handleSelect({ kind: 'list', value: l.id })}
            >
              <span className="icon">{l.icon}</span>
              <span className="label truncate">{l.name}</span>
              <span className="count">{l.bookmark_count}</span>
            </div>
          ))}
        </div>

        {/* 标签 */}
        {tags.length > 0 && (
          <div className="section">
            <div className="section-title"><span>标签</span></div>
            {tags.map(t => (
              <div
                key={t.id}
                className={'item' + (activeTag(t.id) ? ' active' : '')}
                onClick={() => handleSelect({ kind: 'tag', value: t.id })}
              >
                <span className="icon" style={{ color: t.color }}>#</span>
                <span className="label truncate">{t.name}</span>
                <span className="count">{t.bookmark_count}</span>
              </div>
            ))}
          </div>
        )}
      </div>

      <SidebarBottomNav />
      <SidebarFooter onRefresh={onRefresh} />
    </aside>
    </>
  )
}

function SidebarFooter({ onRefresh }) {
  const [user, setUser] = useState(null)
  useEffect(() => {
    api.config().catch(() => {})
  }, [])
  return (
    <div className="footer">
      <span className="muted" style={{ fontSize: 11 }}>已登录</span>
      <span className="spacer" />
      <button className="btn ghost icon" title="刷新" onClick={onRefresh}>↻</button>
    </div>
  )
}

// Sidebar 底部快捷入口：统计 + 设置 + 监控中心
function SidebarBottomNav() {
  const loc = useLocation()
  const onSettings = loc.pathname.startsWith('/settings')
  const onMonitor = loc.pathname.startsWith('/monitor')
  const onStats = loc.pathname.startsWith('/stats')
  const onTranscripts = loc.pathname.startsWith('/transcripts')
  return (
    <div className="sidebar-bottom-nav">
      <NavLink
        to="/transcripts"
        className={'sidebar-bottom-link' + (onTranscripts ? ' active' : '')}
      >
        <span className="icon">📄</span>
        <span className="label">文稿</span>
      </NavLink>
      <NavLink
        to="/stats"
        className={'sidebar-bottom-link' + (onStats ? ' active' : '')}
      >
        <span className="icon">📊</span>
        <span className="label">统计</span>
      </NavLink>
      <NavLink
        to="/settings/tokens"
        className={'sidebar-bottom-link' + (onSettings ? ' active' : '')}
      >
        <span className="icon">⚙️</span>
        <span className="label">设置</span>
      </NavLink>
      <NavLink
        to="/monitor/jobs"
        className={'sidebar-bottom-link' + (onMonitor ? ' active' : '')}
      >
        <span className="icon">📋</span>
        <span className="label">监控中心</span>
      </NavLink>
    </div>
  )
}
