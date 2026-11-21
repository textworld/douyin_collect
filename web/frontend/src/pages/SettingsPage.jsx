import { useCallback, useEffect, useMemo, useState } from "react";
import { useParams, Navigate, useLocation } from "react-router-dom";
import { api } from "../api.js";
import { useAuth } from "../contexts/AuthContext.jsx";
import { showToast } from "../components/Toaster.jsx";
import OssSettingsPage from "./OssSettingsPage.jsx";
import CollectionSettingsPage from "./CollectionSettingsPage.jsx";

// 合法 tab 列表
const VALID_TABS = new Set(["tokens", "agents", "backups", "oss", "collection", "download"]);
const DEFAULT_TAB = "tokens";

function extractTabFromParam(param) {
  if (param && VALID_TABS.has(param)) return param;
  return DEFAULT_TAB;
}

// SettingsPage 只负责路由分发 + auth 守卫；结构（topbar / main / monitor-page-inner）由 SettingsLayout 提供。
export default function SettingsPage() {
  const { user } = useAuth();
  const location = useLocation();
  const { tab: routeTab } = useParams();
  const pathnameTab = location.pathname.split("/")[2];
  const tab = extractTabFromParam(routeTab || pathnameTab);

  if (!user) {
    return <Navigate to="/login" replace />;
  }

  if (tab === "tokens") return <TokensTab />;
  if (tab === "agents") return <AgentsTab />;
  if (tab === "backups") return <BackupsTab />;
  if (tab === "oss") return <OssSettingsTab />;
  if (tab === "collection") return <CollectionSettingsTab />;
  if (tab === "download") return <DownloadTab />;
  return null;
}

// ─── Collection Tab ────────────────────────────────────
function CollectionSettingsTab() {
  return <CollectionSettingsPage />
}

// ─── Download Tab（视频下载方式全局设置）────────────────
function DownloadTab() {
  const [method, setMethod] = useState('jiji262')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    let mounted = true
    ;(async () => {
      try {
        setLoading(true)
        const dm = await api.getDownloadMethod()
        if (mounted && dm && dm.method) setMethod(dm.method)
      } catch (e) {
        showToast(`读取下载方式失败：${e.message}`, 'error')
      } finally {
        if (mounted) setLoading(false)
      }
    })()
    return () => { mounted = false }
  }, [])

  const handleChange = async (next) => {
    if (next === method || saving) return
    const prev = method
    setMethod(next)  // 乐观更新
    setSaving(true)
    try {
      await api.setDownloadMethod(next)
      showToast(`已切换到 ${next}（agent 下次任务生效）`, 'ok')
    } catch (e) {
      setMethod(prev)  // 回滚
      showToast(`保存失败：${e.message}`, 'error')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="settings-tab-content">
      <section className="settings-section">
        <h3>视频下载方式</h3>
        <p className="muted" style={{ fontSize: 12, marginBottom: 12 }}>
          全局设置，所有 agent 在每次拉任务之前都会拉一次这个值（不缓存）。
          改了之后下一次任务立即生效，不用重启 agent。
        </p>
        {loading ? (
          <div className="muted">读取中…</div>
        ) : (
          <div className="form-row">
            <label>下载方式</label>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
              <label style={{ flex: 1, minWidth: 220, display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                <input
                  type="radio"
                  name="download-method"
                  value="jiji262"
                  checked={method === 'jiji262'}
                  disabled={saving}
                  onChange={() => handleChange('jiji262')}
                />
                <span>
                  <strong>jiji262</strong>{' '}
                  <span className="muted" style={{ fontSize: 12 }}>（推荐：浏览器签名，对限流鲁棒）</span>
                </span>
              </label>
              <label style={{ flex: 1, minWidth: 220, display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
                <input
                  type="radio"
                  name="download-method"
                  value="tikhub"
                  checked={method === 'tikhub'}
                  disabled={saving}
                  onChange={() => handleChange('tikhub')}
                />
                <span>
                  <strong>TikHub</strong>{' '}
                  <span className="muted" style={{ fontSize: 12 }}>（HTTP API，简单但可能被限流）</span>
                </span>
              </label>
            </div>
            {saving && (
              <span className="muted" style={{ fontSize: 12, marginLeft: 8 }}>保存中…</span>
            )}
          </div>
        )}
        <div className="muted" style={{ fontSize: 12, marginTop: 12, lineHeight: 1.6 }}>
          <strong>说明：</strong>
          <ul style={{ marginTop: 4, paddingLeft: 20 }}>
            <li><strong>jiji262</strong>：调用 jiji262/douyin-downloader CLI 走 Playwright 浏览器路径，能绕过抖音的 ArgusSecurityPlugin 风控。需要登录态 cookies（见 collection 页）。</li>
            <li><strong>TikHub</strong>：直接 HTTP 调 TikHub API 拿视频 URL，简单快速，但高频调用容易被限流（HTTP 400/403）。</li>
          </ul>
        </div>
      </section>
    </div>
  )
}

// ─── OSS Tab ─────────────────────────────────────────────
function OssSettingsTab() {
  return <OssSettingsPage />
}

// ─── 各 Tab 组件 ───────────────────────────────────────────────

// ─── Tokens Tab（参考 monitor/jobs 的视觉结构） ─────────────────

const TOKEN_STATES = {
  active:  { label: '活跃',   icon: '●', color: 'ok' },
  unused:  { label: '未使用', icon: '○', color: 'dim' },
  expired: { label: '已过期', icon: '⌛', color: 'err' },
}

function tokenState(t) {
  if (t.expires_at && new Date(t.expires_at) < new Date()) return 'expired'
  if (!t.last_used) return 'unused'
  return 'active'
}

function TokensTab() {
  const [tokens, setTokens] = useState([])
  const [filter, setFilter] = useState('all')           // all / active / unused / expired
  const [expandedId, setExpandedId] = useState(null)
  const [creating, setCreating] = useState(false)
  const [newName, setNewName] = useState("")
  const [newScopes, setNewScopes] = useState("read,write")
  const [newToken, setNewToken] = useState(null)        // {id, name, token, scopes, created_at}

  const load = useCallback(async () => {
    try {
      setTokens(await api.listTokens())
    } catch (e) {
      showToast(e.message, 'error')
    }
  }, [])

  useEffect(() => { load() }, [load])

  const counts = useMemo(() => {
    const c = { all: tokens.length, active: 0, unused: 0, expired: 0 }
    for (const t of tokens) {
      const s = tokenState(t)
      if (c[s] !== undefined) c[s]++
    }
    return c
  }, [tokens])

  const filtered = useMemo(() => {
    if (filter === 'all') return tokens
    return tokens.filter(t => tokenState(t) === filter)
  }, [tokens, filter])

  async function create() {
    if (!newName.trim()) return
    try {
      const r = await api.createToken({ name: newName, scopes: newScopes, expires_in_days: 30 })
      setNewToken(r)
      setNewName("")
      setCreating(false)
      load()
    } catch (e) {
      showToast(e.message, 'error')
    }
  }

  async function del(id, name) {
    if (!confirm(`删除 token「${name}」？`)) return
    try {
      await api.deleteToken(id)
      showToast(`已删除 ${name}`, 'ok')
      if (expandedId === id) setExpandedId(null)
      load()
    } catch (e) {
      showToast(e.message, 'error')
    }
  }

  const copyText = (text, label) => {
    if (navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(text)
    } else {
      const sel = document.createElement('textarea')
      sel.value = text
      document.body.appendChild(sel)
      sel.select()
      document.execCommand('copy')
      document.body.removeChild(sel)
    }
    showToast(`已复制 ${label}`, 'ok')
  }

  return (
    <>
      {/* ─── Header + Toolbar ─── */}
      <div className="monitor-header">
        <h3>🔑 API Tokens ({counts.all})</h3>
        <div className="monitor-toolbar">
          <button className="btn primary" onClick={() => { setCreating(c => !c); setNewName("") }}>
            {creating ? '✕ 取消' : '+ 创建 token'}
          </button>
          <button className="btn" onClick={load} title="刷新列表">↻</button>
        </div>
      </div>

      {/* ─── 创建表单（折叠） ─── */}
      {creating && (
        <div className="token-create-form">
          <input
            autoFocus
            placeholder="Token 名称（如 my-cli）"
            value={newName}
            onChange={e => setNewName(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter') create()
              if (e.key === 'Escape') { setCreating(false); setNewName("") }
            }}
          />
          <select value={newScopes} onChange={e => setNewScopes(e.target.value)}>
            <option value="read,write">read + write</option>
            <option value="read">read only</option>
            <option value="read,write,agent">read + write + agent</option>
          </select>
          <button className="btn primary" onClick={create} disabled={!newName.trim()}>创建</button>
        </div>
      )}

      {/* ─── 新 Token 一次性提示 ─── */}
      {newToken && (
        <div className="new-token-box">
          <div className="new-token-label">
            ⚠ 新 Token「{newToken.name}」只显示一次，请妥善保存：
          </div>
          <code>{newToken.token}</code>
          <div className="new-token-actions">
            <button className="btn" onClick={() => copyText(newToken.token, '新 token')}>⤴ 复制</button>
            <button className="btn" onClick={() => setNewToken(null)}>我已保存，关闭</button>
          </div>
        </div>
      )}

      {/* ─── 状态筛选 chips ─── */}
      <div className="monitor-filters">
        {[
          { key: 'all',     label: `全部 ${counts.all}` },
          { key: 'active',  label: `● 活跃 ${counts.active}` },
          { key: 'unused',  label: `○ 未使用 ${counts.unused}` },
          { key: 'expired', label: `⌛ 已过期 ${counts.expired}` },
        ].map(c => (
          <button
            key={c.key}
            className={'monitor-chip ' + (filter === c.key ? 'active' : '')}
            onClick={() => setFilter(c.key)}
          >
            {c.label}
          </button>
        ))}
      </div>

      {/* ─── Token 列表 ─── */}
      {filtered.length === 0 ? (
        <div className="empty" style={{ padding: 60 }}>
          <div className="icon">🔑</div>
          <div>{filter === 'all' ? '还没有任何 token' : `没有 ${TOKEN_STATES[filter]?.label || filter} 状态的 token`}</div>
        </div>
      ) : (
        <div className="monitor-list">
          {filtered.map(t => (
            <TokenRow
              key={t.id}
              token={t}
              state={tokenState(t)}
              expanded={expandedId === t.id}
              onToggle={() => setExpandedId(expandedId === t.id ? null : t.id)}
              onDelete={() => del(t.id, t.name)}
              onCopyId={() => copyText(`#${t.id}`, 'token id')}
            />
          ))}
        </div>
      )}
    </>
  )
}

function TokenRow({ token, state, expanded, onToggle, onDelete, onCopyId }) {
  const s = TOKEN_STATES[state]
  const scopeList = token.scopes.split(',').map(x => x.trim()).filter(Boolean)
  return (
    <div className={'monitor-row status-' + state + (expanded ? ' expanded' : '')}>
      <div className="monitor-row-main" onClick={onToggle}>
        <span className="monitor-row-icon">🔑</span>
        <span className="monitor-row-kind">{token.name}</span>
        <div className="token-scope-chips">
          {scopeList.map(sc => (
            <code key={sc} className={'token-scope-chip scope-' + sc}>{sc}</code>
          ))}
        </div>
        <span className={'monitor-row-status status-' + state}>
          {s.icon} {s.label}
        </span>
        <span className="monitor-row-time muted">
          {token.last_used ? `${relativeTime(token.last_used)}使用` : '从未使用'}
        </span>
        <span className="monitor-row-time muted">
          {relativeTime(token.created_at)}创建
        </span>
        {token.expires_at && (
          <span className="monitor-row-time muted">⌛ {token.expires_at.slice(0, 10)} 到期</span>
        )}
      </div>
      <div className="monitor-row-actions">
        <span className="muted" style={{ fontSize: 11 }}>#{token.id}</span>
        <button className="btn ghost" onClick={onCopyId} title="复制 ID（用于 CLI / Agent 配置）">⤴</button>
        <button className="btn ghost danger" onClick={onDelete} title="删除">✕</button>
      </div>

      {expanded && (
        <div className="monitor-log-panel">
          <div className="monitor-log-header">
            <strong>Token 详情 #{token.id} · {token.name}</strong>
            <span className="spacer" />
            <button className="btn ghost icon" onClick={onToggle} title="收起">✕</button>
          </div>
          <div className="token-detail-grid">
            <div className="token-detail-row">
              <span className="field-label">ID</span>
              <code>{token.id}</code>
            </div>
            <div className="token-detail-row">
              <span className="field-label">名称</span>
              <span>{token.name}</span>
            </div>
            <div className="token-detail-row">
              <span className="field-label">Scopes</span>
              <code>{token.scopes}</code>
            </div>
            <div className="token-detail-row">
              <span className="field-label">创建时间</span>
              <span>{token.created_at}</span>
            </div>
            <div className="token-detail-row">
              <span className="field-label">最后使用</span>
              <span>{token.last_used || '从未使用'}</span>
            </div>
            <div className="token-detail-row">
              <span className="field-label">过期时间</span>
              <span>{token.expires_at || '永不过期'}</span>
            </div>
          </div>
          <div className="token-detail-note">
            💡 完整 token 在创建时已显示并由你保存，后端不存储明文，无法再次查看。如需重新获得，请删除后重建。
          </div>
        </div>
      )}
    </div>
  )
}

function relativeTime(iso) {
  if (!iso) return '—'
  const ms = Date.now() - new Date(iso).getTime()
  if (ms < 0) return '刚刚'
  if (ms < 60_000) return `${Math.floor(ms / 1000)}s 前`
  if (ms < 3_600_000) return `${Math.floor(ms / 60_000)}m 前`
  if (ms < 86_400_000) return `${Math.floor(ms / 3_600_000)}h 前`
  return `${Math.floor(ms / 86_400_000)}d 前`
}

function AgentsTab() {
  const [agents, setAgents] = useState([]);

  async function load() {
    const r = await api.listAgents();
    setAgents(r);
  }
  useEffect(() => { load(); }, []);

  async function del(id) {
    if (!confirm("删除 agent？")) return;
    await api.deleteAgent(id);
    load();
  }

  return (
    <>
      <div className="monitor-header">
        <h3>🤖 Agents ({agents.length})</h3>
        <div className="monitor-toolbar">
          <button className="btn" onClick={load} title="刷新">↻</button>
        </div>
      </div>

      <p className="muted" style={{ lineHeight: 1.6, maxWidth: 760 }}>
        远程下载代理。Agent 启动时用 username/password 注册自己，领取 download_tasks，
        下载完后调用 <code>/api/agent/upload</code> 走服务端上传到 OSS。
      </p>

      <pre className="agent-cli-pre">{`# 在另一台机器上启动 agent：
python3 -m agents.agent \\
  --server http://YOUR_HOST:9700 \\
  --username textworld --password 123456 \\
  --name my-laptop

# 也可手动指定代理池：
DOUYIN_AGENT_PROXY_MODE=static \\
DOUYIN_AGENT_PROXIES="http://user:pass@1.2.3.4:8080,..." \\
python3 -m agents.agent --server ...`}
      </pre>

      {agents.length === 0 ? (
        <div className="empty" style={{ padding: 60 }}>
          <div className="icon">🤖</div>
          <div>还没有 agent 注册</div>
          <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
            运行上面命令即可注册一台机器
          </div>
        </div>
      ) : (
        <div className="monitor-list">
          {agents.map(a => (
            <div key={a.id} className="monitor-row agent-row">
              <div className="monitor-row-main">
                <span className="monitor-row-icon">{a.online ? '🟢' : '🔴'}</span>
                <span className="monitor-row-kind">{a.name}</span>
                <code className="token-scope-chip">{a.id}</code>
                <span className={"monitor-row-time " + (a.online ? 'ok' : 'muted')}>
                  {a.online ? '在线' : '离线'} · 心跳 {a.last_seen}
                </span>
                <span className="monitor-row-time muted">注册 {a.created_at}</span>
              </div>
              <div className="monitor-row-actions">
                <button className="btn ghost danger" onClick={() => del(a.id)}>✕ 删除</button>
              </div>
            </div>
          ))}
        </div>
      )}
    </>
  )
}

function BackupsTab() {
  const [backups, setBackups] = useState([]);
  const [busy, setBusy] = useState(false);

  async function load() {
    const r = await api.listBackups();
    setBackups(r);
  }
  useEffect(() => { load(); }, []);

  async function runNow() {
    setBusy(true);
    try { await api.runBackup(); load(); }
    finally { setBusy(false); }
  }

  async function restore(key) {
    if (!confirm(`确定恢复 ${key}？当前数据会被覆盖。`)) return;
    await api.restoreBackup(key);
    alert("恢复成功。请重启服务。");
  }

  return (
    <>
      <div className="monitor-header">
        <h3>💾 备份管理 ({backups.length})</h3>
        <div className="monitor-toolbar">
          <button className="btn primary" onClick={runNow} disabled={busy}>
            {busy ? '备份中...' : '⚡ 立即备份'}
          </button>
          <button className="btn" onClick={load} title="刷新">↻</button>
        </div>
      </div>

      <p className="muted" style={{ lineHeight: 1.6, maxWidth: 760 }}>
        数据库 + dist 目录打包成 tar.gz 上传到 OSS。
        服务默认每天 UTC 19:00（CST 03:00）自动备份，保留最近 30 份。
      </p>

      {backups.length === 0 ? (
        <div className="empty" style={{ padding: 60 }}>
          <div className="icon">💾</div>
          <div>还没有任何备份</div>
          <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
            点 “⚡ 立即备份” 触发首次备份
          </div>
        </div>
      ) : (
        <div className="monitor-list">
          {backups.map(b => (
            <div key={b.key} className="monitor-row">
              <div className="monitor-row-main">
                <span className="monitor-row-icon">💾</span>
                <code className="token-scope-chip">{b.key}</code>
                <span className="monitor-row-time muted">{Math.round((b.size || 0) / 1024)} KB</span>
                <span className="monitor-row-time muted">{b.last_modified}</span>
              </div>
              <div className="monitor-row-actions">
                <button className="btn ghost danger" onClick={() => restore(b.key)}>↩ 恢复</button>
              </div>
            </div>
          ))}
        </div>
      )}
    </>
  )
}