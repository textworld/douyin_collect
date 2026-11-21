import { useEffect, useMemo, useRef, useState } from 'react'
import TagPill from './TagPill.jsx'
import { api, fileMediaUrl, fileUrl } from '../api.js'

function fmtSize(b) {
  if (!b) return ''
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`
  if (b < 1024 * 1024 * 1024) return `${(b / 1024 / 1024).toFixed(1)} MB`
  return `${(b / 1024 / 1024 / 1024).toFixed(2)} GB`
}

export default function BookmarkDetail({ bookmark, job, onClose, onChange, onDelete, onNotify }) {
  const [editing, setEditing] = useState(false)
  const [form, setForm] = useState(null)
  const [tagInput, setTagInput] = useState('')
  const [galleryIdx, setGalleryIdx] = useState(0)
  const [bulkRetrying, setBulkRetrying] = useState(false)
  const videoRef = useRef(null)

  // 计算当前下载状态（与 BookmarkCard.computeStatus 逻辑一致，但返回 detail 版本字段）
  const statusInfo = useMemo(() => {
    const isMedia = bookmark && (bookmark.type === 'video' || bookmark.type === 'gallery')
    if (!isMedia) return null
    // 与 BookmarkCard.computeStatus 同语义：
    // cloud 仅看 oss_url；local 是 content_path 但无 oss_url；其余看 job。
    if (job && (job.status === 'running' || job.status === 'pending')) {
      return {
        label: job.status === 'pending' ? '⏳ 等待中' : `⏳ 下载中 ${Math.round(job.progress || 0)}%`,
        className: 'status-downloading',
      }
    }
    if (bookmark.oss_url) {
      return { label: '☁️ 已上云', className: 'status-cloud' }
    }
    if (bookmark.content_path) {
      return { label: '📥 已下载', className: 'status-local' }
    }
    if (job && job.status === 'failed') {
      return { label: '✕ 下载失败', className: 'status-failed' }
    }
    return { label: '⏳ 待下载', className: 'status-pending' }
  }, [bookmark, job])

  useEffect(() => {
    if (!bookmark) return
    setEditing(false)
    setForm({
      title: bookmark.title || '',
      description: bookmark.description || '',
      image_url: bookmark.image_url || '',
      list_id: bookmark.list_id || '',
      tags: (bookmark.tags || []).map(t => t.name),
    })
    setTagInput('')
    setGalleryIdx(0)
  }, [bookmark?.id])

  if (!bookmark) return null

  const isVideo = bookmark.type === 'video'
  const isGallery = bookmark.type === 'gallery'
  const galleryCount = isGallery ? 1 + (bookmark.media_items?.length || 0) : 0

  const save = async () => {
    try {
      const updated = await api.patchBookmark(bookmark.id, {
        title: form.title || null,
        description: form.description || null,
        image_url: form.image_url || null,
        list_id: form.list_id || null,
        tags: form.tags,
      })
      onChange(updated)
      setEditing(false)
      onNotify?.('已保存', 'ok')
    } catch (e) {
      onNotify?.(e.message, 'error')
    }
  }

  const del = async () => {
    if (!confirm(`删除书签「${bookmark.title || bookmark.url}」？\n\n本地文件不会被删除。`)) return
    try {
      await api.deleteBookmark(bookmark.id)
      onDelete?.(bookmark.id)
    } catch (e) {
      onNotify?.(e.message, 'error')
    }
  }

  const [transcript, setTranscript] = useState(null)
  const [transcribing, setTranscribing] = useState(false)

  const loadTranscript = async () => {
    try {
      const r = await api.getTranscript(bookmark.id)
      setTranscript(r)
    } catch (e) {}
  }

  useEffect(() => { setTranscript(null); if (bookmark?.id) loadTranscript() }, [bookmark?.id])

  const startTranscribe = async () => {
    setTranscribing(true)
    try {
      await api.transcribe(bookmark.id)
      onNotify?.('转写任务已启动', 'info')
      const start = Date.now()
      const timer = setInterval(async () => {
        if (Date.now() - start > 120000) { clearInterval(timer); setTranscribing(false); return }
        const r = await api.getTranscript(bookmark.id)
        if (r && r.provider !== 'pending') {
          setTranscript(r)
          setTranscribing(false)
          clearInterval(timer)
        }
      }, 3000)
    } catch (e) {
      onNotify?.(e.message, 'error')
      setTranscribing(false)
    }
  }

  const redownload = async () => {
    try {
      await api.redownload(bookmark.id)
      onNotify?.('已触发重新下载', 'info')
    } catch (e) {
      onNotify?.(e.message, 'error')
    }
  }

  // 一键重试所有失败的 download job（跨整个书签集合，不只是当前书签）
  const bulkRetry = async () => {
    if (bulkRetrying) return
    if (!confirm('一键重试所有未下载成功的视频？\n\n同书签会去重（每个只重试一次），已在进行中的会被跳过。')) return
    setBulkRetrying(true)
    try {
      const r = await api.retryAllFailedDownloads()
      const parts = []
      parts.push(`创建 ${r.created} 个重试任务`)
      if (r.skipped_active) parts.push(`跳过 ${r.skipped_active} 个已在进行中`)
      if (r.skipped_missing) parts.push(`跳过 ${r.skipped_missing} 个无效书签`)
      onNotify?.(parts.join('，'), r.created > 0 ? 'ok' : 'info')
    } catch (e) {
      onNotify?.(e.message, 'error')
    } finally {
      setBulkRetrying(false)
    }
  }

  const addTag = () => {
    const name = tagInput.trim().replace(/^#/, '')
    if (!name) return
    if (form.tags.includes(name)) {
      setTagInput('')
      return
    }
    setForm({ ...form, tags: [...form.tags, name] })
    setTagInput('')
  }

  return (
    <>
      <div className="detail-overlay" onClick={onClose} />
      <aside className="detail-panel">
        <header>
          <span className="title">{bookmark.title || '(无标题)'}</span>
          {statusInfo && (
            <span className={'status-badge detail-header-badge ' + statusInfo.className} title={statusInfo.label}>
              {statusInfo.label}
            </span>
          )}
          <button className="btn ghost icon" onClick={onClose} title="关闭 (Esc)">✕</button>
        </header>

        <div className="body">
          {/* Hero media */}
          {isVideo && (bookmark.content_path || bookmark.oss_url) && (
            <div className="hero-image">
              <video ref={videoRef} controls preload="metadata"
                     src={fileUrl(bookmark.id)} />
              {bookmark.local_released && (
                <div style={{ fontSize: 12, color: 'var(--text-dim)', marginTop: 6 }}>
                  ☁️ 本地已释放，视频流来自云端 OSS（每次访问都会重新生成签名 URL）
                </div>
              )}
            </div>
          )}
          {isGallery && galleryCount > 0 && (
            <GalleryViewer
              bookmark={bookmark}
              idx={galleryIdx}
              setIdx={setGalleryIdx}
              count={galleryCount}
            />
          )}
          {!isVideo && !isGallery && bookmark.image_url && (
            <div className="hero-image">
              <img src={bookmark.image_url} alt="" />
            </div>
          )}
          {isVideo && !bookmark.content_path && !bookmark.oss_url && bookmark.share && (
            <div className="hero-image" style={{
              padding: 32, textAlign: 'center', background: 'var(--bg-hover)',
              color: 'var(--text-dim)',
            }}>
              <div style={{ fontSize: 32, marginBottom: 8 }}>⏳</div>
              <div>视频正在下载…</div>
              <button className="btn" style={{ marginTop: 12 }} onClick={redownload}>
                重新下载
              </button>
            </div>
          )}
          {isGallery && galleryCount === 0 && bookmark.share && (
            <div className="hero-image" style={{
              padding: 32, textAlign: 'center', background: 'var(--bg-hover)',
              color: 'var(--text-dim)',
            }}>
              <div style={{ fontSize: 32, marginBottom: 8 }}>⏳</div>
              <div>图集正在下载…</div>
              <button className="btn" style={{ marginTop: 12 }} onClick={redownload}>
                重新下载
              </button>
            </div>
          )}

          {/* ASR 转写 */}
          {isVideo && bookmark.content_path && (
            <div className="transcript-box">
              <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                <strong>🎤 语音转写</strong>
                <span style={{ color: '#888', fontSize: 12 }}>
                  {transcript ? `provider=${transcript.provider}` : '未转写'}
                </span>
                <button className="btn ghost" disabled={transcribing}
                        onClick={startTranscribe}>
                  {transcribing ? '转写中…' : (transcript ? '重新转写' : '开始转写')}
                </button>
              </div>
              {transcript && (
                <pre style={{
                  background: 'var(--bg)', padding: 12, marginTop: 12,
                  borderRadius: 6, whiteSpace: 'pre-wrap', wordBreak: 'break-word',
                  maxHeight: 200, overflow: 'auto', fontSize: 13,
                }}>{transcript.text || '(空)'}</pre>
              )}
            </div>
          )}

          {/* 编辑/查看 切换 */}
          {editing ? (
            <EditForm form={form} setForm={setForm}
                      tagInput={tagInput} setTagInput={setTagInput}
                      addTag={addTag} />
          ) : (
            <ViewMode bookmark={bookmark} onEdit={() => setEditing(true)} fmtSize={fmtSize} />
          )}

          {/* 操作按钮 */}
          <div style={{ display: 'flex', gap: 8, marginTop: 20, flexWrap: 'wrap' }}>
            {editing ? (
              <>
                <button className="btn primary" onClick={save}>保存</button>
                <button className="btn" onClick={() => setEditing(false)}>取消</button>
              </>
            ) : (
              <>
                <button className="btn" onClick={() => setEditing(true)}>编辑</button>
                {bookmark.url && (
                  <a className="btn" href={bookmark.url} target="_blank" rel="noreferrer">打开</a>
                )}
                {isVideo && (bookmark.content_path || bookmark.oss_url) && (
                  <a className="btn" href={fileUrl(bookmark.id)} download>下载文件</a>
                )}
                {isGallery && galleryCount > 0 && (
                  <a className="btn" href={fileMediaUrl(bookmark.id, 0)} download target="_blank" rel="noreferrer">
                    下载封面
                  </a>
                )}
                {(isVideo || isGallery) && bookmark.share && (
                  <button className="btn" onClick={redownload}>重新下载</button>
                )}
                <button
                  className="btn ghost bulk-retry"
                  onClick={bulkRetry}
                  disabled={bulkRetrying}
                  title="一键重试所有未下载成功的视频（强制用 jiji262）"
                >
                  {bulkRetrying ? '重试中…' : '↻ 一键重试所有失败'}
                </button>
                <span className="spacer" />
                <button className="btn danger" onClick={del}>删除</button>
              </>
            )}
          </div>
        </div>
      </aside>
    </>
  )
}

function ViewMode({ bookmark, onEdit, fmtSize }) {
  return (
    <div>
      {bookmark.description && (
        <div className="field">
          <div className="field-label">描述</div>
          <div className="description">{bookmark.description}</div>
        </div>
      )}

      {bookmark.tags?.length > 0 && (
        <div className="field">
          <div className="field-label">标签</div>
          <div className="row" style={{ flexWrap: 'wrap' }}>
            {bookmark.tags.map(t => <TagPill key={t.id} tag={t} />)}
          </div>
        </div>
      )}

      <div className="field">
        <div className="field-label">URL</div>
        <div className="field-value mono truncate">
          {bookmark.url ? <a href={bookmark.url} target="_blank" rel="noreferrer">{bookmark.url}</a> : '—'}
        </div>
      </div>

      {bookmark.source_domain && (
        <div className="field">
          <div className="field-label">来源</div>
          <div className="field-value">{bookmark.source_domain}</div>
        </div>
      )}

      {bookmark.oss_url && (
        <div className="field">
          <div className="field-label">云端存储</div>
          <div className="field-value" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span>☁️ 已上云</span>
            <code style={{
              fontSize: 11, color: 'var(--text-dim)',
              background: 'var(--bg)', padding: '2px 6px', borderRadius: 3,
            }}>{bookmark.oss_url}</code>
            <button className="btn ghost" style={{ fontSize: 12, padding: '2px 8px' }}
                    onClick={async () => {
                      try {
                        const r = await api.getOssUrl(bookmark.id)
                        await navigator.clipboard.writeText(r.url)
                        onNotify?.(`已复制临时下载链接（${Math.round((r.expires_in || 604800) / 3600)} 小时有效）`, 'info')
                      } catch (e) {
                        onNotify?.(e.message, 'error')
                      }
                    }}>复制临时下载链接</button>
          </div>
        </div>
      )}

      {bookmark.type === 'video' && bookmark.content_size && (
        <div className="field">
          <div className="field-label">文件大小</div>
          <div className="field-value">{fmtSize(bookmark.content_size)}</div>
        </div>
      )}

      {bookmark.share && (
        <div className="field">
          <div className="field-label">原始分享文本</div>
          <div className="field-value mono" style={{ fontSize: 12, color: 'var(--text-dim)' }}>
            {bookmark.share}
          </div>
        </div>
      )}

      <div className="field">
        <div className="field-label">创建时间</div>
        <div className="field-value">{new Date(bookmark.created_at).toLocaleString()}</div>
      </div>
    </div>
  )
}

function EditForm({ form, setForm, tagInput, setTagInput, addTag }) {
  return (
    <div>
      <div className="form-row">
        <label>标题</label>
        <input value={form.title} onChange={e => setForm({ ...form, title: e.target.value })} />
      </div>
      <div className="form-row">
        <label>描述</label>
        <textarea
          rows={4}
          value={form.description}
          onChange={e => setForm({ ...form, description: e.target.value })}
        />
      </div>
      <div className="form-row">
        <label>封面 URL</label>
        <input value={form.image_url} onChange={e => setForm({ ...form, image_url: e.target.value })} />
      </div>
      <div className="form-row">
        <label>标签 <span className="hint">回车添加</span></label>
        <div className="row" style={{ flexWrap: 'wrap', gap: 6 }}>
          {form.tags.map((name, i) => (
            <TagPill key={name} tag={{ name }}
                     removable
                     onRemove={() => setForm({ ...form, tags: form.tags.filter((_, j) => j !== i) })} />
          ))}
          <input
            value={tagInput}
            onChange={e => setTagInput(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter' || e.key === ',') { e.preventDefault(); addTag() }
            }}
            placeholder="新标签..."
            style={{ flex: '0 0 auto', minWidth: 120 }}
          />
        </div>
      </div>
    </div>
  )
}


// ─────────────────────── 图集 / Gallery 阅图器 ───────────────────────

function GalleryViewer({ bookmark, idx, setIdx, count }) {
  // 键盘翻页：← → Home End
  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'ArrowLeft') setIdx((idx - 1 + count) % count)
      else if (e.key === 'ArrowRight') setIdx((idx + 1) % count)
      else if (e.key === 'Home') setIdx(0)
      else if (e.key === 'End') setIdx(count - 1)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [idx, count, setIdx])

  const item = idx === 0 ? null : (bookmark.media_items?.[idx - 1] || null)
  const itemLabel = item
    ? `${item.size ? fmtSize(item.size) : ''}${item.oss_url ? '  ☁️' : ''}`
    : `${bookmark.content_size ? fmtSize(bookmark.content_size) : ''}${bookmark.local_released ? '  ☁️' : ''}`

  return (
    <div className="gallery-viewer">
      <div className="gallery-main">
        <img
          key={idx}
          src={fileMediaUrl(bookmark.id, idx)}
          alt={`图 ${idx + 1}/${count}`}
          className="gallery-img"
          onError={e => { e.currentTarget.alt = '加载失败' }}
        />
        <button
          className="gallery-nav prev"
          onClick={() => setIdx((idx - 1 + count) % count)}
          disabled={count <= 1}
          title="上一张 (←)"
        >‹</button>
        <button
          className="gallery-nav next"
          onClick={() => setIdx((idx + 1) % count)}
          disabled={count <= 1}
          title="下一张 (→)"
        >›</button>
      </div>
      <div className="gallery-toolbar">
        <span className="gallery-counter">{idx + 1} / {count}</span>
        <span className="gallery-item-info">{itemLabel}</span>
        <a className="btn ghost"
           href={fileMediaUrl(bookmark.id, idx)} download
           target="_blank" rel="noreferrer">
          下载这张
        </a>
      </div>
      {count > 1 && (
        <div className="gallery-thumbs">
          {Array.from({ length: count }).map((_, i) => (
            <img
              key={i}
              src={fileMediaUrl(bookmark.id, i)}
              alt=""
              className={'gallery-thumb' + (i === idx ? ' active' : '')}
              onClick={() => setIdx(i)}
              onError={e => { e.currentTarget.style.display = 'none' }}
            />
          ))}
        </div>
      )}
    </div>
  )
}
