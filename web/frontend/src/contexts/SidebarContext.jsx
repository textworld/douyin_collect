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
  const [statusCounts, setStatusCounts] = useState({ cloud: 0, local: 0, downloading: 0, failed: 0, pending: 0, media_total: 0, total: 0 })
  const [statusCountsType, setStatusCountsType] = useState(null)  // 记录当前 statusCounts 对应的 type
  const [lists, setLists] = useState([])
  const [tags, setTags] = useState([])
  const [config, setConfig] = useState(null)
  const [current, setCurrent] = useState(loadCurrent)

  useEffect(() => {
    try { localStorage.setItem(CURRENT_KEY, JSON.stringify(current)) } catch {}
  }, [current])

  // 当 current.kind=='type' 且 value 是 video/gallery 时，刷新 status counts
  const refreshStatusCounts = useCallback(async (type) => {
    if (type !== 'video' && type !== 'gallery') {
      setStatusCountsType(null)
      return
    }
    try {
      const r = await api.statusCounts({ type })
      setStatusCounts(r)
      setStatusCountsType(type)
    } catch (e) {
      console.warn('statusCounts failed', e)
    }
  }, [])

  useEffect(() => {
    const t = (current.kind === 'type') ? current.value : null
    refreshStatusCounts(t)
  }, [current.kind, current.value, refreshStatusCounts])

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
      // status counts 跟 bookmarkStats 是不同维度，单独刷新
      // 用当前 current.value 决定 type（如果是 video/gallery 才需要）
      const cur = JSON.parse(localStorage.getItem(CURRENT_KEY) || '{"kind":"all"}')
      const t = (cur.kind === 'type') ? cur.value : null
      if (t === 'video' || t === 'gallery') {
        try {
          const sc = await api.statusCounts({ type: t })
          setStatusCounts(sc)
          setStatusCountsType(t)
        } catch {}
      }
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
    <SidebarContext.Provider value={{ counts, lists, tags, config, current, setCurrent, refreshMeta, createList, statusCounts, statusCountsType }}>
      {children}
    </SidebarContext.Provider>
  )
}

export function useSidebar() {
  const ctx = useContext(SidebarContext)
  if (!ctx) throw new Error('useSidebar must be used inside <SidebarProvider>')
  return ctx
}