import { useAuth } from '../contexts/AuthContext.jsx'
import { Link } from 'react-router-dom'

export default function TopBar({ search, onSearch, onAdd, view, onToggleView, cdpAvailable, config, onToggleMenu }) {
  const { user, logout } = useAuth()

  const toggleTheme = () => {
    const cur = document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark'
    const next = cur === 'light' ? 'dark' : 'light'
    document.documentElement.setAttribute('data-theme', next)
    localStorage.setItem('dc-theme', next)
  }

  return (
    <header className="topbar">
      <button
        className="menu-toggle"
        onClick={onToggleMenu}
        title="菜单"
        aria-label="打开菜单"
      >
        ☰
      </button>

      <div className="search">
        <span className="icon">🔍</span>
        <input
          type="search"
          placeholder="搜索标题、描述、URL..."
          value={search}
          onChange={e => onSearch(e.target.value)}
          enterKeyHint="search"
        />
      </div>

      <span className="spacer" />

      <span className={'cdp-badge ' + (cdpAvailable ? 'on' : 'off')} title="Chrome DevTools Protocol">
        <span style={{ width: 6, height: 6, borderRadius: '50%', background: 'currentColor' }} />
        CDP {cdpAvailable ? '已连接' : '离线'}
      </span>

      {config?.oss_enabled && (
        <span className="cdp-badge on" title={`云端存储: ${config.oss_provider}/${config.oss_bucket}`}>
          ☁️ OSS
        </span>
      )}

      <Link to="/settings/tokens" className="btn ghost">⚙️ 设置</Link>

      <button className="btn" onClick={onToggleView} title="切换视图">
        {view === 'grid' ? '☰ 列表' : '▦ 网格'}
      </button>

      <button className="btn ghost icon" onClick={toggleTheme} title="切换主题">
        <ThemeIcon />
      </button>

      <button className="btn primary" onClick={onAdd}>+ 添加</button>
    </header>
  )
}

function ThemeIcon() {
  const isDark = document.documentElement.getAttribute('data-theme') !== 'light'
  return <span>{isDark ? '🌙' : '☀️'}</span>
}
