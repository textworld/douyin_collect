import TagPill from './TagPill.jsx'
import { fileUrl } from '../api.js'

const TYPE_LABEL = { link: '链接', video: '视频', note: '笔记', image: '图片' }

function fmtSize(b) {
  if (!b) return ''
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`
  if (b < 1024 * 1024 * 1024) return `${(b / 1024 / 1024).toFixed(1)} MB`
  return `${(b / 1024 / 1024 / 1024).toFixed(2)} GB`
}

export default function BookmarkCard({ bookmark, onClick, onTagClick, job }) {
  const isVideo = bookmark.type === 'video'
  const hasContent = !!bookmark.content_path
  const placeholder =
    bookmark.type === 'video' ? (hasContent ? '🎬' : '⏳') :
    bookmark.type === 'note' ? '📝' :
    bookmark.type === 'image' ? '🖼️' : '🔗'

  const progress = job && (job.status === 'pending' || job.status === 'running')
    ? job.progress : null

  return (
    <div className="card" onClick={() => onClick(bookmark)}>
      <div className="thumb">
        {bookmark.image_url ? (
          <img src={bookmark.image_url} alt="" loading="lazy"
               onError={e => { e.currentTarget.style.display = 'none' }} />
        ) : (
          <span className="placeholder">{placeholder}</span>
        )}
        <span className="type-badge">{TYPE_LABEL[bookmark.type] || bookmark.type}</span>
        {bookmark.source_domain && (
          <span className="domain">{bookmark.source_domain}</span>
        )}
        {progress != null && (
          <div className="video-progress" style={{ width: `${progress}%` }} />
        )}
      </div>

      <div className="body">
        <div className="title line-clamp-2">{bookmark.title || bookmark.url || '(无标题)'}</div>
        {bookmark.description && (
          <div className="desc line-clamp-2">{bookmark.description}</div>
        )}
        {bookmark.tags?.length > 0 && (
          <div className="tags">
            {bookmark.tags.slice(0, 4).map(t => (
              <TagPill key={t.id} tag={t} onClick={e => { e.stopPropagation(); onTagClick?.(t) }} />
            ))}
            {bookmark.tags.length > 4 && (
              <span className="tag">+{bookmark.tags.length - 4}</span>
            )}
          </div>
        )}
        <div className="meta">
          <span>{new Date(bookmark.created_at).toLocaleDateString()}</span>
          {bookmark.content_size && <span>{fmtSize(bookmark.content_size)}</span>}
        </div>
      </div>
    </div>
  )
}
