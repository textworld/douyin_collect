import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom'
import { AuthProvider, useAuth } from './contexts/AuthContext.jsx'
import { SidebarProvider } from './contexts/SidebarContext.jsx'
import LoginPage from './pages/LoginPage.jsx'
import HomePage from './pages/HomePage.jsx'
import StatisticsPage from './pages/StatisticsPage.jsx'
import TranscriptsPage from './pages/TranscriptsPage.jsx'
import SettingsPage from './pages/SettingsPage.jsx'
import JobsMonitorPage from './pages/JobsMonitorPage.jsx'
import AgentsMonitorPage from './pages/AgentsMonitorPage.jsx'
import OssSettingsPage from './pages/OssSettingsPage.jsx'
import SettingsLayout from './components/SettingsLayout.jsx'
import ErrorBoundary from './components/ErrorBoundary.jsx'
import Toaster from './components/Toaster.jsx'

// ─── 路由守卫 ─────────────────────────────────────────
function RequireAuth({ children }) {
  const { user, needsSetup, loading } = useAuth()
  if (loading) {
    return <div className="login-page"><div className="muted">加载中…</div></div>
  }
  // 首次访问、未初始化账号 → 让用户先到 /login 注册
  if (!user) {
    return <Navigate to="/login" replace />
  }
  return <SidebarProvider>{children}</SidebarProvider>
}

// ─── 登录页守卫：已登录则直接进首页 ────────────────────────
function RedirectIfAuthed({ children }) {
  const { user, loading } = useAuth()
  if (loading) {
    return <div className="login-page"><div className="muted">加载中…</div></div>
  }
  if (user) {
    return <Navigate to="/" replace />
  }
  return children
}

// ─── 路由：按 URL 路径分发（历史模式，不用 #）─────────
function AppRoutes() {
  return (
    <Routes>
      {/* 未受保护路由 */}
      <Route path="/login" element={<RedirectIfAuthed><LoginPage /></RedirectIfAuthed>} />

      {/* 受保护路由 */}
      <Route path="/" element={<RequireAuth><HomePage /></RequireAuth>} />
      <Route path="/stats" element={<RequireAuth><StatisticsPage /></RequireAuth>} />
      <Route path="/transcripts" element={<RequireAuth><TranscriptsPage /></RequireAuth>} />
      <Route path="/settings" element={<Navigate to="/settings/tokens" replace />} />
      <Route path="/settings/:tab" element={<RequireAuth><SettingsLayout><SettingsPage /></SettingsLayout></RequireAuth>} />
      <Route path="/monitor" element={<Navigate to="/monitor/jobs" replace />} />
      <Route path="/monitor/jobs" element={<RequireAuth><JobsMonitorPage /></RequireAuth>} />
      <Route path="/monitor/agents" element={<RequireAuth><AgentsMonitorPage /></RequireAuth>} />

      {/* 未命中：交给首页路由处理重定向 */}
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <ErrorBoundary>
        <AuthProvider>
          <AppRoutes />
          <Toaster />
        </AuthProvider>
      </ErrorBoundary>
    </BrowserRouter>
  )
}
