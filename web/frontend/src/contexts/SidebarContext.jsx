import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { api } from '../api.js'
import { showToast } from '../components/Toaster.jsx'

const EMPTY_COUNTS = { total: 0, link: 0, video: 0, note: 0, image: 0 }
const CURRENT_KEY = 'dc-sidebar-current'

const SidebarContext = createContext(null)

function loadCurrent() {
  try {
    const v = localStorage.getItem(CURRENT_KEY)
    return v ? JSON.parse(v) : { kind: 'all' }
  } catch {
    return { kind: 'all' }
  }
}

export function SidebarProvider({ children }) {
  const [counts, setCounts] = useState(EMPTY_COUNTS)
  const [lists, setLists] = useState([])
  const [tags, setTags] = useState([])
  const [config, setConfig] = useState(null)
  const [current, setCurrent] = useState(loadCurrent)

  useEffect(() => {
    try { localStorage.setItem(CURRENT_KEY, JSON.stringify(current)) } catch {}
  }, [current])

  const refreshMeta = useCallback(async () => {
    try {
      const [c, ls, tg, cfg] = await Promise.all([
        api.bookmarkStats(),
        api.listLists(),
        api.listTags(),
        api.config(),
      ])
      setCounts(c)
      setLists(ls)
      setTags(tg)
      setConfig(cfg)
    } catch {}
  }, [])

  useEffect(() => { refreshMeta() }, [refreshMeta])

  const createList = useCallback(async (name) => {
    try {
      await api.createList({ name })
      await refreshMeta()
      showToast(`已创建列表「${name}」`, 'ok')
    } catch (e) {
      showToast(e.message, 'error')
    }
  }, [refreshMeta])

  return (
    <SidebarContext.Provider value={{ counts, lists, tags, config, current, setCurrent, refreshMeta, createList }}>
      {children}
    </SidebarContext.Provider>
  )
}

export function useSidebar() {
  const ctx = useContext(SidebarContext)
  if (!ctx) throw new Error('useSidebar must be used inside <SidebarProvider>')
  return ctx
}