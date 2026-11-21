import { useCallback, useState } from 'react'
import { NavLink, useNavigate } from 'react-router-dom'
import Sidebar from './Sidebar.jsx'
import { useSidebar } from '../contexts/SidebarContext.jsx'

export default function SettingsLayout({ children }) {
  const navigate = useNavigate()
  const { counts, lists, tags, current, setCurrent, refreshMeta, createList } = useSidebar()
  const [menuOpen, setMenuOpen] = useState(false)
  const handleSelect = useCallback((sel) => {
    setCurrent(sel)
    navigate('/')
  }, [setCurrent, navigate])
  return (
    <div className="app">
      <Sidebar
        current={current}
        onSelect={handleSelect}
        counts={counts}
        lists={lists}
        tags={tags}
        onCreateList={createList}
        onRefresh={refreshMeta}
        open={menuOpen}
        onClose={() => setMenuOpen(false)}
        deactivateFilter
      />
      <header className="topbar" style={{ padding: '0 24px' }}>
        <span style={{ fontSize: 17, fontWeight: 600 }}>⚙️ 设置</span>
        <span className="spacer" />
        <SettingsTabs />
      </header>
      <main className="main">
        <div className="monitor-page-inner">{children}</div>
      </main>
    </div>
  )
}

function SettingsTabs() {
  return (
    <div style={{
      display: 'flex', gap: 4,
      background: 'var(--bg)', borderRadius: 'var(--radius-sm)', padding: 3,
    }}>
      <NavLink to="/settings/tokens" style={({ isActive }) => ({
        padding: '6px 14px', borderRadius: 4,
        fontSize: 13, fontWeight: 500, textDecoration: 'none',
        color: isActive ? 'var(--text)' : 'var(--text-dim)',
        background: isActive ? 'var(--bg-card)' : 'transparent',
        boxShadow: isActive ? 'var(--shadow)' : 'none',
      })}>API Tokens</NavLink>
      <NavLink to="/settings/agents" style={({ isActive }) => ({
        padding: '6px 14px', borderRadius: 4,
        fontSize: 13, fontWeight: 500, textDecoration: 'none',
        color: isActive ? 'var(--text)' : 'var(--text-dim)',
        background: isActive ? 'var(--bg-card)' : 'transparent',
        boxShadow: isActive ? 'var(--shadow)' : 'none',
      })}>Agents</NavLink>
      <NavLink to="/settings/backups" style={({ isActive }) => ({
        padding: '6px 14px', borderRadius: 4,
        fontSize: 13, fontWeight: 500, textDecoration: 'none',
        color: isActive ? 'var(--text)' : 'var(--text-dim)',
        background: isActive ? 'var(--bg-card)' : 'transparent',
        boxShadow: isActive ? 'var(--shadow)' : 'none',
      })}>备份</NavLink>
      <NavLink to="/settings/oss" style={({ isActive }) => ({
        padding: '6px 14px', borderRadius: 4,
        fontSize: 13, fontWeight: 500, textDecoration: 'none',
        color: isActive ? 'var(--text)' : 'var(--text-dim)',
        background: isActive ? 'var(--bg-card)' : 'transparent',
        boxShadow: isActive ? 'var(--shadow)' : 'none',
      })}>☁️ OSS</NavLink>
      <NavLink to="/settings/collection" style={({ isActive }) => ({
        padding: '6px 14px', borderRadius: 4,
        fontSize: 13, fontWeight: 500, textDecoration: 'none',
        color: isActive ? 'var(--text)' : 'var(--text-dim)',
        background: isActive ? 'var(--bg-card)' : 'transparent',
        boxShadow: isActive ? 'var(--shadow)' : 'none',
      })}>⭐ 收藏同步</NavLink>
      <NavLink to="/settings/download" style={({ isActive }) => ({
        padding: '6px 14px', borderRadius: 4,
        fontSize: 13, fontWeight: 500, textDecoration: 'none',
        color: isActive ? 'var(--text)' : 'var(--text-dim)',
        background: isActive ? 'var(--bg-card)' : 'transparent',
        boxShadow: isActive ? 'var(--shadow)' : 'none',
      })}>🎬 下载</NavLink>
    </div>
  )
}