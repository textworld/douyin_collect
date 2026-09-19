// 简单的 fetch 包装，自动带 cookie、抛错。

const BASE = import.meta.env.DEV ? '' : ''  // 同源

// 可选：存一个 API token 用于 Bearer 认证 (如 CLI 脚本场景)
let _bearer = null
export function setBearer(token) { _bearer = token }
export function clearBearer() { _bearer = null }
export function getBearer() { return _bearer }

async function request(path, opts = {}) {
  const headers = { ...(opts.headers || {}) }
  // 自动检测是否 multipart，不设 Content-Type 让浏览器自动加 boundary
  if (opts.body && !(opts.body instanceof FormData) && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json'
  }
  if (_bearer) headers['Authorization'] = `Bearer ${_bearer}`

  const res = await fetch(BASE + path, {
    credentials: 'same-origin',
    ...opts,
    headers,
  })
  if (res.status === 401) {
    // 触发上层 AuthContext 重新检查
    window.dispatchEvent(new CustomEvent('dc:unauthorized'))
    throw new Error('未登录')
  }
  if (!res.ok) {
    let msg = res.statusText
    try {
      const data = await res.json()
      msg = data.detail || data.error || JSON.stringify(data)
    } catch {}
    throw new Error(msg || `${res.status} ${res.statusText}`)
  }
  if (res.status === 204) return null
  return res.json()
}

export const api = {
  // auth
  authStatus: () => request('/api/auth/status'),
  setup: (body) => request('/api/auth/setup', { method: 'POST', body: JSON.stringify(body) }),
  login: (body) => request('/api/auth/login', { method: 'POST', body: JSON.stringify(body) }),
  logout: () => request('/api/auth/logout', { method: 'POST' }),

  // config
  config: () => request('/api/config'),

  // bookmarks
  listBookmarks: (params = {}) => {
    const q = new URLSearchParams(
      Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== '')
    )
    return request('/api/bookmarks?' + q.toString())
  },
  getBookmark: (id) => request(`/api/bookmarks/${id}`),
  createBookmark: (body) => request('/api/bookmarks', { method: 'POST', body: JSON.stringify(body) }),
  patchBookmark: (id, body) => request(`/api/bookmarks/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deleteBookmark: (id) => request(`/api/bookmarks/${id}`, { method: 'DELETE' }),
  bookmarkStats: () => request('/api/bookmarks/stats'),
  fetchMetadata: (url) => request(`/api/bookmarks/fetch_metadata?url=${encodeURIComponent(url)}`, { method: 'POST' }),
  redownload: (id) => request(`/api/bookmarks/${id}/redownload`, { method: 'POST' }),

  // lists
  listLists: () => request('/api/lists'),
  createList: (body) => request('/api/lists', { method: 'POST', body: JSON.stringify(body) }),
  deleteList: (id) => request(`/api/lists/${id}`, { method: 'DELETE' }),

  // tags
  listTags: () => request('/api/tags'),
  createTag: (body) => request('/api/tags', { method: 'POST', body: JSON.stringify(body) }),
  deleteTag: (id) => request(`/api/tags/${id}`, { method: 'DELETE' }),

  // jobs（监控页用）
  listJobs: (params = {}) => {
    const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== ''))
    return request('/api/jobs?' + q.toString())
  },
  getJobLogs: (id) => request(`/api/jobs/${id}/logs`),
  retryJob: (id) => request(`/api/jobs/${id}/retry`, { method: 'POST' }),
  deleteJob: (id) => request(`/api/jobs/${id}`, { method: 'DELETE' }),

  // OSS 设置页
  getOssSettings: () => request('/api/settings/oss'),
  updateOssSettings: (data) => request('/api/settings/oss', { method: 'PUT', body: JSON.stringify(data) }),
  testOssConnection: () => request('/api/settings/oss/test', { method: 'POST' }),

  // M1: API Tokens
  listTokens: () => request('/api/tokens'),
  createToken: (body) => request('/api/tokens', { method: 'POST', body: JSON.stringify(body) }),
  deleteToken: (id) => request(`/api/tokens/${id}`, { method: 'DELETE' }),

  // M2: Agents
  listAgents: () => request('/api/agents'),
  registerAgent: (body) => request('/api/agent/register', { method: 'POST', body: JSON.stringify(body) }),
  deleteAgent: (id) => request(`/api/agents/${id}`, { method: 'DELETE' }),

  // M3: ASR
  getTranscript: (id) => request(`/api/bookmarks/${id}/transcript`),
  transcribe: (id) => request(`/api/bookmarks/${id}/transcribe`, { method: 'POST' }),

  // M5: import/export
  exportBookmarks: (format) => request('/api/export?format=' + format),
  importBookmarks: (format, file) => {
    const fd = new FormData()
    fd.append('file', file)
    return request('/api/import?format=' + format, { method: 'POST', body: fd })
  },
  importSample: (format) => request('/api/import/sample/' + format),

  // M6: backups
  listBackups: () => request('/api/backups'),
  runBackup: () => request('/api/backups/run', { method: 'POST' }),
  restoreBackup: (key) => request('/api/backups/restore?key=' + encodeURIComponent(key), { method: 'POST' }),
}

export function fileUrl(bookmarkId) {
  return `/api/files/${bookmarkId}`
}
