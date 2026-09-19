import { useEffect, useState } from 'react'

// 简易 toast 系统：通过 window.dispatchEvent 触发
export function showToast(text, kind = 'info', ttl = 3000) {
  window.dispatchEvent(new CustomEvent('dc:toast', { detail: { text, kind, ttl } }))
}

export default function Toaster() {
  const [toasts, setToasts] = useState([])

  useEffect(() => {
    const handler = (e) => {
      const { text, kind, ttl } = e.detail
      const id = Date.now() + Math.random()
      setToasts(prev => [...prev, { id, text, kind }])
      setTimeout(() => setToasts(prev => prev.filter(t => t.id !== id)), ttl || 3000)
    }
    window.addEventListener('dc:toast', handler)
    return () => window.removeEventListener('dc:toast', handler)
  }, [])

  return (
    <div className="toast-container">
      {toasts.map(t => (
        <div key={t.id} className={'toast ' + t.kind}>
          <span style={{ flex: 1 }}>{t.text}</span>
        </div>
      ))}
    </div>
  )
}
