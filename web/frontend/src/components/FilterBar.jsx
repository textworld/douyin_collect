import { useMemo } from 'react'

// 排序选项（值与后端 BOOKMARK_SORTS 对应）
export const SORT_OPTIONS = [
  { value: 'created_desc', label: '最新添加' },
  { value: 'created_asc', label: '最早添加' },
  { value: 'updated_desc', label: '最近更新' },
  { value: 'updated_asc', label: '最早更新' },
  { value: 'title_asc', label: '标题 A→Z' },
  { value: 'title_desc', label: '标题 Z→A' },
  { value: 'size_desc', label: '体积 大→小' },
  { value: 'size_asc', label: '体积 小→大' },
]

// 筛选维度（值与后端 query 参数对应）
export const STATUS_OPTIONS = [
  { value: '', label: '全部状态' },
  { value: 'cloud', label: '☁️ 已上云' },
  { value: 'local', label: '📥 已下载' },
  { value: 'downloading', label: '⏳ 下载中' },
  { value: 'failed', label: '✕ 下载失败' },
  { value: 'pending', label: '⏱ 待下载' },
]

export const STORAGE_OPTIONS = [
  { value: '', label: '全部位置' },
  { value: 'cloud', label: '云端有副本' },
  { value: 'local', label: '仅本地有文件' },
  { value: 'none', label: '尚未下载' },
]

export const RANGE_OPTIONS = [
  { value: '', label: '全部时间' },
  { value: '7', label: '最近 7 天' },
  { value: '30', label: '最近 30 天' },
  { value: '90', label: '最近 90 天' },
  { value: '365', label: '最近一年' },
]

export const SIZE_OPTIONS = [
  { value: '', label: '全部体积' },
  { value: 'lt10', label: '< 10 MB' },
  { value: '10to100', label: '10 – 100 MB' },
  { value: 'gt100', label: '> 100 MB' },
]

const MB = 1024 * 1024

/** 把「时间范围」预设换算成 date_from（YYYY-MM-DD，本地时区）。 */
export function rangeToDateFrom(range) {
  if (!range) return undefined
  const days = parseInt(range, 10)
  if (!days || Number.isNaN(days)) return undefined
  const d = new Date()
  d.setDate(d.getDate() - days)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

/** 把「体积」预设换算成 size_min / size_max（字节）。 */
export function sizeToRange(size) {
  switch (size) {
    case 'lt10':
      return { size_max: 10 * MB }
    case '10to100':
      return { size_min: 10 * MB, size_max: 100 * MB }
    case 'gt100':
      return { size_min: 100 * MB }
    default:
      return {}
  }
}

/** 把界面筛选状态翻译成后端 query 参数。 */
export function filtersToParams(filters = {}) {
  const params = {}
  if (filters.status) params.status = filters.status
  if (filters.storage) params.storage = filters.storage
  if (filters.method) params.method = filters.method
  if (filters.source) params.source_domain = filters.source
  const dateFrom = rangeToDateFrom(filters.range)
  if (dateFrom) params.date_from = dateFrom
  Object.assign(params, sizeToRange(filters.size))
  return params
}

/**
 * 排序 + 筛选工具栏。
 *
 * filters = { status, storage, method, source, range, size }
 */
export default function FilterBar({ sort, onSortChange, filters, onFiltersChange, facets, total, shown }) {
  const set = (key) => (e) => {
    const value = e.target.value
    onFiltersChange({ ...filters, [key]: value })
  }

  // 当前生效的筛选（用于 chips）
  const activeChips = useMemo(() => {
    const chips = []
    if (filters.status) {
      const o = STATUS_OPTIONS.find((x) => x.value === filters.status)
      chips.push({ key: 'status', label: `状态：${o ? o.label.replace(/^[^\w\u4e00-\u9fa5]+/, '') : filters.status}` })
    }
    if (filters.storage) {
      const o = STORAGE_OPTIONS.find((x) => x.value === filters.storage)
      chips.push({ key: 'storage', label: `位置：${o ? o.label : filters.storage}` })
    }
    if (filters.range) {
      const o = RANGE_OPTIONS.find((x) => x.value === filters.range)
      chips.push({ key: 'range', label: o ? o.label : `最近 ${filters.range} 天` })
    }
    if (filters.size) {
      const o = SIZE_OPTIONS.find((x) => x.value === filters.size)
      chips.push({ key: 'size', label: `体积：${o ? o.label : filters.size}` })
    }
    if (filters.method) chips.push({ key: 'method', label: `方式：${filters.method}` })
    if (filters.source) chips.push({ key: 'source', label: `来源：${filters.source}` })
    return chips
  }, [filters])

  const clearAll = () => onFiltersChange({})
  const hasFilters = activeChips.length > 0

  return (
    <div className="filter-bar">
      <div className="filter-bar-row">
        <label className="filter-field">
          <span>排序</span>
          <select value={sort} onChange={(e) => onSortChange(e.target.value)}>
            {SORT_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>{o.label}</option>
            ))}
          </select>
        </label>

        <label className="filter-field">
          <span>状态</span>
          <select value={filters.status || ''} onChange={set('status')}>
            {STATUS_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>{o.label}</option>
            ))}
          </select>
        </label>

        <label className="filter-field">
          <span>位置</span>
          <select value={filters.storage || ''} onChange={set('storage')}>
            {STORAGE_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>{o.label}</option>
            ))}
          </select>
        </label>

        <label className="filter-field">
          <span>时间</span>
          <select value={filters.range || ''} onChange={set('range')}>
            {RANGE_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>{o.label}</option>
            ))}
          </select>
        </label>

        <label className="filter-field">
          <span>体积</span>
          <select value={filters.size || ''} onChange={set('size')}>
            {SIZE_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>{o.label}</option>
            ))}
          </select>
        </label>

        <label className="filter-field">
          <span>方式</span>
          <select value={filters.method || ''} onChange={set('method')}>
            <option value="">全部方式</option>
            {(facets?.methods || []).map((m) => (
              <option key={m} value={m}>{m}</option>
            ))}
          </select>
        </label>

        <label className="filter-field">
          <span>来源</span>
          <select value={filters.source || ''} onChange={set('source')}>
            <option value="">全部来源</option>
            {(facets?.source_domains || []).map((d) => (
              <option key={d} value={d}>{d}</option>
            ))}
          </select>
        </label>

        {hasFilters && (
          <button className="btn ghost btn-sm" onClick={clearAll}>清除筛选</button>
        )}
      </div>

      {hasFilters && (
        <div className="filter-chips">
          {activeChips.map((c) => (
            <button
              key={c.key}
              className="filter-chip"
              title="点击移除该筛选"
              onClick={() => onFiltersChange({ ...filters, [c.key]: '' })}
            >
              {c.label} <span className="x">×</span>
            </button>
          ))}
        </div>
      )}

      {total != null && (
        <div className="filter-summary">
          {total > shown ? `显示 ${shown} 条，共 ${total} 条（可继续筛选）` : `共 ${total} 条`}
        </div>
      )}
    </div>
  )
}
