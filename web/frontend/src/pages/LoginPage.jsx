import { useState } from 'react'
import { useAuth } from '../contexts/AuthContext.jsx'

export default function LoginPage() {
  const { needsSetup, login, setup } = useAuth()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')

  const submit = async () => {
    setError('')
    if (username.length < 2) { setError('用户名至少 2 个字符'); return }
    if (password.length < 4) { setError('密码至少 4 个字符'); return }
    if (needsSetup && password !== confirm) { setError('两次输入的密码不一致'); return }
    setSubmitting(true)
    try {
      if (needsSetup) {
        await setup(username, password)
      } else {
        await login(username, password)
      }
    } catch (e) {
      setError(e.message)
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="login-page">
      <div className="login-card">
        <div className="brand">
          <div className="logo">🎬</div>
          <h1>拾光 · Douyin Collect</h1>
          <span className="subtitle">
            {needsSetup ? '首次访问 · 设置管理员账号' : '登录到你的收藏夹'}
          </span>
        </div>

        {error && <div className="error">{error}</div>}

        <div className="form-row">
          <label>用户名</label>
          <input
            autoFocus
            value={username}
            onChange={e => setUsername(e.target.value)}
            onKeyDown={e => e.key === 'Enter' && submit()}
            placeholder="任意名字"
          />
        </div>
        <div className="form-row">
          <label>密码</label>
          <input
            type="password"
            value={password}
            onChange={e => setPassword(e.target.value)}
            onKeyDown={e => e.key === 'Enter' && submit()}
            placeholder="至少 4 个字符"
          />
        </div>
        {needsSetup && (
          <div className="form-row">
            <label>再次输入密码</label>
            <input
              type="password"
              value={confirm}
              onChange={e => setConfirm(e.target.value)}
              onKeyDown={e => e.key === 'Enter' && submit()}
            />
          </div>
        )}

        <button className="btn primary submit" onClick={submit} disabled={submitting}>
          {submitting ? '处理中...' : (needsSetup ? '创建账号并进入' : '登录')}
        </button>

        <div style={{ marginTop: 16, fontSize: 11, color: 'var(--text-faint)', textAlign: 'center' }}>
          {needsSetup ? '单用户系统 · 此账号将拥有所有数据' : '忘记密码？删除 web/backend/data/douyin.db 重新初始化'}
        </div>
      </div>
    </div>
  )
}
