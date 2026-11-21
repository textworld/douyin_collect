import TagPill from './TagPill.jsx'
import { fileMediaUrl } from '../api.js'

const TYPE_LABEL = { link: '链接', video: '视频', note: '笔记', image: '图片', gallery: '图集' }

function fmtSize(b) {
  if (!b) return ''
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`
  if (b < 1024 * 1024 * 1024) return `${(b / 1024 / 1024).toFixed(1)} MB`
  return `${(b / 1024 / 1024 / 1024).toFixed(2)} GB`
}

// 依据 bookmark + 最新 job 算出下载状态。返回 { state, label, className, progress }
// state 取值：
//   - 'cloud'       : 已上云（本地释放）
//   - 'local'       : 本地已下载（未上云）
//   - 'downloading' : 正在下载（pending / running）
//   - 'failed'      : 下载失败
//   - 'pending'     : 待下载（没 content 也没 in-flight job）
//   - 'idle'        : 非视频/图集类型（不显示 badge）
function computeStatus(bookmark, job) {
  const isMedia = bookmark.type === 'video' || bookmark.type === 'gallery'
  if (!isMedia) return { state: 'idle' }
  // 状态语义：
  //   cloud  — oss_url 已设置（无论 local_released 与否）。canonical 副本在云上，
  //            本地是否存在只是 cleanup 状态。
  //   local  — 仅本地有文件（content_path 有，oss_url 没有，从未上云）
  //   pending— 两者都没，下载还未跑
  //   downloading / failed — 由最新 job 状态决定
  //
  // 优先级：downloading > cloud > local > failed > pending
  // （已有 oss_url 的文件即使最近一次重试失败，仍保持 cloud——用户视角下文件在云上）
  if (job && (job.status === 'running' || job.status === 'pending')) {
    return {
      state: 'downloading',
      label: job.status === 'pending' ? '⏳ 等待中' : `⏳ 下载中 ${Math.round(job.progress || 0)}%`,
      className: 'status-downloading',
      progress: job.progress,
    }
  }
  if (bookmark.oss_url) {
    return { state: 'cloud', label: '☁️ 已上云', className: 'status-cloud' }
  }
  if (bookmark.content_path) {
    return { state: 'local', label: '📥 已下载', className: 'status-local' }
  }
  if (job && job.status === 'failed') {
    return { state: 'failed', label: '✕ 下载失败', className: 'status-failed' }
  }
  return { state: 'pending', label: '⏳ 待下载', className: 'status-pending' }
}

export default function BookmarkCard({ bookmark, onClick, onTagClick, job }) {
  const isVideo = bookmark.type === 'video'
  const isGallery = bookmark.type === 'gallery'
  // placeholder：oss_url 优先（云是 canonical），其次 content_path（本地），最后 ⏳
  const cloudIcon = bookmark.oss_url
  const localIcon = !bookmark.oss_url && bookmark.content_path
  const placeholder =
    bookmark.type === 'video' ? (cloudIcon ? '☁️' : localIcon ? '🎬' : '⏳') :
    bookmark.type === 'gallery' ? (cloudIcon ? '☁️🖼️' : localIcon ? '🖼️' : '⏳') :
    bookmark.type === 'note' ? '📝' :
    bookmark.type === 'image' ? '🖼️' : '🔗'

  // hasContent 仍要给 gallery cover / hero 渲染使用
  const hasContent = !!(bookmark.content_path || bookmark.oss_url)
  const status = computeStatus(bookmark, job)
  const progress = status.state === 'downloading' ? status.progress : null

  // gallery cover：优先 image_url，没有就走 fileMediaUrl(id, 0)（会 302 去云端）
  const galleryCount = isGallery ? 1 + (bookmark.media_items?.length || 0) : 0

  return (
    <div className="card" onClick={() => onClick(bookmark)}>
      <div className="thumb">
        {bookmark.image_url ? (
          <img src={bookmark.image_url} alt="" loading="lazy"
               onError={e => { e.currentTarget.style.display = 'none' }} />
        ) : isGallery && hasContent ? (
          // gallery 拿封面（OSS / 本地）
          <img src={fileMediaUrl(bookmark.id, 0)} alt="" loading="lazy"
               onError={e => { e.currentTarget.style.display = 'none' }} />
        ) : (
          <span className="placeholder">{placeholder}</span>
        )}
        <span className="type-badge">{TYPE_LABEL[bookmark.type] || bookmark.type}</span>
        {isGallery && galleryCount > 1 && (
          <span className="gallery-count">🖼️ {galleryCount}</span>
        )}
        {bookmark.source_domain && (
          <span className="domain">{bookmark.source_domain}</span>
        )}
        {status.state !== 'idle' && (
          <span className={'status-badge ' + status.className} title={status.label}>
            {status.label}
          </span>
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
