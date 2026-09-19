import { useEffect, useState } from 'react'

const TYPE_OPTIONS = [
  { key: 'link',  label: '🔗 链接', placeholder: 'https://example.com/article' },
  { key: 'video', label: '🎬 抖音视频', placeholder: '粘贴抖音分享文本（推荐）或短链/aweme_id' },
  { key: 'note',  label: '📝 笔记', placeholder: '随便写点什么...' },
  { key: 'image', label: '🖼️ 图片 URL', placeholder: 'https://example.com/image.jpg' },
]

export default function AddBookmarkModal({ lists, onClose, onCreated, onNotify }) {
  const [type, setType] = useState('link')
  const [url, setUrl] = useState('')
  const [share, setShare] = useState('')
  const [note, setNote] = useState('')
  const [listId, setListId] = useState('')
  const [tagInput, setTagInput] = useState('')
  const [tags, setTags] = useState([])
  const [submitting, setSubmitting] = useState(false)
  const [preview, setPreview] = useState(null)

  const current = TYPE_OPTIONS.find(o => o.key === type)

  // 链接类型时尝试预览 metadata（CDP 优先，HTTP 降级）
  useEffect(() => {
    if (type !== 'link' || !url.startsWith('http')) {
      setPreview(null)
      return
    }
    const t = setTimeout(() => {
      fetch(`/api/bookmarks/fetch_metadata?url=${encodeURIComponent(url)}`, {
        method: 'POST', credentials: 'same-origin',
      })
        .then(r => r.ok ? r.json() : null)
        .then(d => d && setPreview(d))
        .catch(() => {})
    }, 600)
    return () => clearTimeout(t)
  }, [url, type])

  const submit = async () => {
    setSubmitting(true)
    try {
      let payload
      if (type === 'video') {
        payload = { type, share: share.trim() || url.trim(), list_id: listId || null, tags, fetch_metadata: false }
      } else if (type === 'note') {
        payload = { type, title: note.split('\n')[0].slice(0, 80), description: note, list_id: listId || null, tags }
      } else {
        payload = { type, url: url.trim(), list_id: listId || null, tags, fetch_metadata: !preview }
      }
      const bm = await fetch('/api/bookmarks', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }).then(r => { if (!r.ok) throw new Error('创建失败'); return r.json() })

      onCreated(bm)
      onNotify?.(`已添加：${bm.title || bm.url || bm.id}`, 'ok')
      onClose()
    } catch (e) {
      onNotify?.(e.message, 'error')
    } finally {
      setSubmitting(false)
    }
  }

  const addTag = () => {
    const name = tagInput.trim().replace(/^#/, '')
    if (!name || tags.includes(name)) return
    setTags([...tags, name])
    setTagInput('')
  }

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal" onClick={e => e.stopPropagation()}>
        <header>
          <h2>添加书签</h2>
          <button className="btn ghost icon" onClick={onClose}>✕</button>
        </header>
        <div className="body">
          {/* 类型选择 */}
          <div className="form-row">
            <label>类型</label>
            <div className="type-tabs">
              {TYPE_OPTIONS.map(o => (
                <button
                  key={o.key}
                  className={type === o.key ? 'active' : ''}
                  onClick={() => setType(o.key)}
                >
                  {o.label}
                </button>
              ))}
            </div>
          </div>

          {/* 主输入 */}
          <div className="form-row">
            <label>{type === 'note' ? '内容' : 'URL / 分享文本'}</label>
            {type === 'note' ? (
              <textarea
                rows={6}
                value={note}
                onChange={e => setNote(e.target.value)}
                placeholder="随便写点什么..."
              />
            ) : type === 'video' ? (
              <textarea
                rows={3}
                value={share}
                onChange={e => setShare(e.target.value)}
                placeholder={current.placeholder}
                style={{ fontFamily: 'ui-monospace, monospace', fontSize: 13 }}
              />
            ) : (
              <input
                value={url}
                onChange={e => setUrl(e.target.value)}
                placeholder={current.placeholder}
              />
            )}
            <span className="hint">
              {type === 'video' && '提交后会异步下载（TikHub $0.001/次）'}
              {type === 'link' && '提交时自动抓 title / 封面（CDP 优先）'}
            </span>
          </div>

          {/* 预览（仅 link） */}
          {preview && type === 'link' && preview.title && (
            <div className="form-row">
              <label>预览</label>
              <div style={{
                border: '1px solid var(--border)', borderRadius: 6, padding: 10,
                display: 'flex', gap: 10, alignItems: 'flex-start',
              }}>
                {preview.image && (
                  <img src={preview.image} alt="" style={{ width: 60, height: 40, objectFit: 'cover', borderRadius: 4 }} />
                )}
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontWeight: 500, fontSize: 13 }} className="truncate">{preview.title}</div>
                  <div style={{ fontSize: 11, color: 'var(--text-faint)' }}>{preview.source_domain} · {preview.method}</div>
                </div>
              </div>
            </div>
          )}

          {/* 列表 */}
          {lists.length > 0 && (
            <div className="form-row">
              <label>列表</label>
              <select value={listId} onChange={e => setListId(e.target.value)}>
                <option value="">不归入列表</option>
                {lists.map(l => <option key={l.id} value={l.id}>{l.icon} {l.name}</option>)}
              </select>
            </div>
          )}

          {/* 标签 */}
          <div className="form-row">
            <label>标签 <span className="hint">回车添加</span></label>
            <div className="row" style={{ flexWrap: 'wrap', gap: 6 }}>
              {tags.map((t, i) => (
                <span key={t} className="tag removable">
                  #{t}
                  <span className="x" onClick={() => setTags(tags.filter((_, j) => j !== i))}>×</span>
                </span>
              ))}
              <input
                value={tagInput}
                onChange={e => setTagInput(e.target.value)}
                onKeyDown={e => {
                  if (e.key === 'Enter' || e.key === ',') { e.preventDefault(); addTag() }
                }}
                placeholder="新标签..."
                style={{ minWidth: 120, flex: '0 0 auto' }}
              />
            </div>
          </div>
        </div>

        <div className="footer">
          <button className="btn" onClick={onClose}>取消</button>
          <button className="btn primary" onClick={submit} disabled={submitting}>
            {submitting ? '添加中...' : '添加'}
          </button>
        </div>
      </div>
    </div>
  )
}
