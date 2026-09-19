export default function TagPill({ tag, onClick, onRemove, style }) {
  return (
    <span
      className={'tag' + (onRemove ? ' removable' : '')}
      style={{ ...(tag.color ? { background: tag.color + '22', color: tag.color } : {}), ...style }}
      onClick={onClick}
    >
      #{tag.name}
      {onRemove && (
        <span className="x" onClick={e => { e.stopPropagation(); onRemove(tag) }}>×</span>
      )}
    </span>
  )
}
