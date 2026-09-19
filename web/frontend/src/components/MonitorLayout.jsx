import { useCallback, useState } from 'react'
import { NavLink, Link, useLocation, useNavigate } from 'react-router-dom'
import Sidebar from './Sidebar.jsx'
import { useSidebar } from '../contexts/SidebarContext.jsx'

export default function MonitorLayout({ children }) {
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
        <span style={{ fontSize: 17, fontWeight: 600 }}>📋 监控中心</span>
        <span className="spacer" />
        <MonitorTabs />
      </header>
      <main className="main">
        <div className="monitor-page-inner">{children}</div>
      </main>
    </div>
  )
}

function MonitorTabs() {
  const loc = useLocation()
  return (
    <div style={{
      display: 'flex', gap: 4,
      background: 'var(--bg)', borderRadius: 'var(--radius-sm)', padding: 3,
    }}>
      <NavLink to="/monitor/jobs" style={({ isActive }) => ({
        padding: '6px 14px', borderRadius: 4,
        fontSize: 13, fontWeight: 500, textDecoration: 'none',
        color: isActive ? 'var(--text)' : 'var(--text-dim)',
        background: isActive ? 'var(--bg-card)' : 'transparent',
        boxShadow: isActive ? 'var(--shadow)' : 'none',
      })}>Jobs</NavLink>
      <NavLink to="/monitor/agents" style={({ isActive }) => ({
        padding: '6px 14px', borderRadius: 4,
        fontSize: 13, fontWeight: 500, textDecoration: 'none',
        color: isActive ? 'var(--text)' : 'var(--text-dim)',
        background: isActive ? 'var(--bg-card)' : 'transparent',
        boxShadow: isActive ? 'var(--shadow)' : 'none',
      })}>Agents</NavLink>
    </div>
  )
}
