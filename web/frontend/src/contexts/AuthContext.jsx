import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { api } from '../api.js'

const AuthContext = createContext(null)

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null)
  const [needsSetup, setNeedsSetup] = useState(false)
  const [loading, setLoading] = useState(true)

  const refresh = useCallback(async () => {
    try {
      // 先看 setup 状态
      const status = await api.authStatus()
      setNeedsSetup(status.needs_setup)
      if (!status.needs_setup) {
        try {
          const me = await api.config()  // 任何已登录接口都行，用来验证 cookie
          if (me) setUser({ authed: true })
        } catch {
          setUser(null)
        }
      }
    } catch {
      setUser(null)
      setNeedsSetup(false)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { refresh() }, [refresh])

  useEffect(() => {
    const handler = () => setUser(null)
    window.addEventListener('dc:unauthorized', handler)
    return () => window.removeEventListener('dc:unauthorized', handler)
  }, [])

  const login = async (username, password) => {
    await api.login({ username, password })
    await refresh()
  }

  const setup = async (username, password) => {
    await api.setup({ username, password })
    await refresh()
  }

  const logout = async () => {
    try { await api.logout() } catch {}
    setUser(null)
  }

  return (
    <AuthContext.Provider value={{ user, needsSetup, loading, login, setup, logout, refresh }}>
      {children}
    </AuthContext.Provider>
  )
}

export const useAuth = () => useContext(AuthContext)
