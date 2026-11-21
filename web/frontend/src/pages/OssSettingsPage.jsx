import { useCallback, useEffect, useState } from 'react'
import { api } from '../api.js'
import { showToast } from '../components/Toaster.jsx'

const PROVIDER_LABEL = {
  qiniu: '七牛云（原生 SDK）',
  s3: 'S3 兼容（七牛 S3 / AWS / MinIO / R2）',
}

const QINIU_REGIONS = ['z0', 'z1', 'z2', 'na0', 'as0']

export default function OssSettingsPage() {
  const [settings, setSettings] = useState(null)
  const [loading, setLoading] = useState(true)
  const [testResult, setTestResult] = useState(null)
  const [testing, setTesting] = useState(false)
  const [saving, setSaving] = useState(false)
  const [editMode, setEditMode] = useState(false)

  // 表单字段
  const [form, setForm] = useState({
    enabled: false,
    provider: 's3',
    bucket: '',
    region: 'cn-east-1',
    endpoint_url: '',
    domain: '',
    access_key: '',
    secret_key: '',
  })

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const data = await api.getOssSettings()
      setSettings(data)
      setForm({
        enabled: data.enabled,
        provider: data.provider || 's3',
        bucket: data.bucket || '',
        region: data.region || 'cn-east-1',
        endpoint_url: data.endpoint_url || '',
        domain: data.domain || '',
        access_key: '',
        secret_key: '',
      })
      setTestResult(null)
    } catch (e) {
      showToast(e.message, 'error')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { load() }, [load])

  const runTest = async () => {
    setTesting(true)
    setTestResult(null)
    try {
      const r = await api.testOssConnection()
      setTestResult(r)
      if (r.ok) {
        showToast(`连接成功 · ${r.object_count} 个对象 · ${r.latency_ms}ms`, 'ok')
      } else {
        showToast(r.error || '连接失败', 'error')
      }
    } catch (e) {
      setTestResult({ ok: false, error: e.message })
      showToast(e.message, 'error')
    } finally {
      setTesting(false)
    }
  }

  const updateForm = (field, value) => {
    setForm(f => ({ ...f, [field]: value }))
  }

  const handleSave = async () => {
    setSaving(true)
    try {
      const payload = { ...form }
      if (payload.enabled === false) {
        // 禁用时清空所有字段
        payload.provider = null
        payload.bucket = null
        payload.region = null
        payload.endpoint_url = null
        payload.domain = null
        payload.access_key = ''
        payload.secret_key = ''
      }
      // 清空未填写的可选字段
      if (!payload.endpoint_url) payload.endpoint_url = null
      if (!payload.domain) payload.domain = null
      if (!payload.access_key && !payload.enabled) payload.access_key = null
      if (!payload.secret_key && !payload.enabled) payload.secret_key = null

      await api.updateOssSettings(payload)
      setEditMode(false)
      await load()
      showToast('配置已保存，立即生效（无需重启服务）', 'ok')
      setTestResult(null)
    } catch (e) {
      showToast(e.message, 'error')
    } finally {
      setSaving(false)
    }
  }

  const providerLabel = settings?.provider ? PROVIDER_LABEL[settings.provider] : null

  return (
    <>
      <div className="monitor-header">
        <h3>☁️ 云存储设置</h3>
        <div className="monitor-toolbar">
          {!editMode && (
            <>
              <button className="btn primary" onClick={runTest} disabled={testing || !settings}>
                {testing ? '探测中…' : '⚡ 测试连接'}
              </button>
              <button className="btn" onClick={() => setEditMode(true)} disabled={!settings}>✏️ 编辑</button>
              <button className="btn ghost" onClick={load} title="刷新">↻</button>
            </>
          )}
          {editMode && (
            <>
              <button className="btn primary" onClick={handleSave} disabled={saving}>💾 保存</button>
              <button className="btn ghost" onClick={() => { setEditMode(false); load() }}>取消</button>
            </>
          )}
        </div>
      </div>

      {loading || !settings ? (
        <div className="empty" style={{ padding: 60 }}>
          <div className="icon">⏳</div>
          <div>加载中…</div>
        </div>
      ) : (
        <>
          {/* ─── 状态概览（只读模式） ─── */}
          {!editMode && (
            <div className="oss-status-card">
              <div className="oss-status-row">
                <span className="oss-status-dot" data-enabled={settings.enabled ? 'yes' : 'no'} />
                <span className="oss-status-label">{settings.enabled ? 'OSS 已启用' : 'OSS 未启用'}</span>
                {providerLabel && <code className="oss-provider-badge">{providerLabel}</code>}
              </div>
              {settings.note && (
                <div className="oss-status-note">⚠ {settings.note}</div>
              )}
              {settings.enabled && (
                <p className="muted" style={{ margin: '10px 0 0', fontSize: 13, lineHeight: 1.6 }}>
                  视频下载完成后会自动调用 <code>upload_to_oss()</code> 上传到下方配置的 bucket，并把返回的 URL 存入 <code>bookmarks.oss_url</code>。
                  上传成功后默认会<strong>删除本地文件</strong>以节省磁盘（<code>DOUYIN_RELEASE_LOCAL_AFTER_OSS=0</code> 可关）。
                </p>
              )}
            </div>
          )}

          {/* ─── 编辑表单 ─── */}
          {editMode && (
            <div className="oss-edit-form">
              <div className="oss-form-group">
                <label>
                  <input
                    type="checkbox"
                    checked={form.enabled}
                    onChange={e => updateForm('enabled', e.target.checked)}
                  />
                  <span>启用 OSS 云存储</span>
                </label>
              </div>
              {form.enabled && (
                <>
                  <div className="oss-form-group">
                    <label>Provider</label>
                    <select value={form.provider} onChange={e => updateForm('provider', e.target.value)}>
                      <option value="s3">S3 兼容（推荐：七牛 S3 / AWS / MinIO / R2）</option>
                      <option value="qiniu">七牛云原生 SDK</option>
                    </select>
                  </div>
                  {form.provider === 'qiniu' && (
                    <>
                      <div className="oss-form-group">
                        <label>Bucket</label>
                        <input
                          type="text"
                          value={form.bucket}
                          onChange={e => updateForm('bucket', e.target.value)}
                          placeholder="your-bucket-name"
                        />
                      </div>
                      <div className="oss-form-group">
                        <label>Access Key</label>
                        <input
                          type="text"
                          value={form.access_key}
                          onChange={e => updateForm('access_key', e.target.value)}
                          placeholder="AK..."
                          className="monospace"
                        />
                      </div>
                      <div className="oss-form-group">
                        <label>Secret Key</label>
                        <input
                          type="password"
                          value={form.secret_key}
                          onChange={e => updateForm('secret_key', e.target.value)}
                          placeholder="SK..."
                          className="monospace"
                        />
                      </div>
                      <div className="oss-form-group">
                        <label>Region</label>
                        <select
                          value={form.region}
                          onChange={e => updateForm('region', e.target.value)}
                        >
                          {QINIU_REGIONS.map(r => (
                            <option key={r} value={r}>{r}（{r === 'z0' ? '华东' : r === 'z1' ? '华北' : r === 'z2' ? '华南' : r === 'na0' ? '北美' : '东南亚'}）</option>
                          ))}
                        </select>
                      </div>
                      <div className="oss-form-group">
                        <label>自定义加速域名（可选）</label>
                        <input
                          type="text"
                          value={form.domain}
                          onChange={e => updateForm('domain', e.target.value)}
                          placeholder="https://cdn.example.com"
                        />
                      </div>
                    </>
                  )}
                  {form.provider === 's3' && (
                    <>
                      <div className="oss-form-group">
                        <label>Bucket</label>
                        <input
                          type="text"
                          value={form.bucket}
                          onChange={e => updateForm('bucket', e.target.value)}
                          placeholder="your-bucket-name"
                        />
                      </div>
                      <div className="oss-form-group">
                        <label>Access Key ID</label>
                        <input
                          type="text"
                          value={form.access_key}
                          onChange={e => updateForm('access_key', e.target.value)}
                          placeholder="AKIA..."
                          className="monospace"
                        />
                      </div>
                      <div className="oss-form-group">
                        <label>Secret Access Key</label>
                        <input
                          type="password"
                          value={form.secret_key}
                          onChange={e => updateForm('secret_key', e.target.value)}
                          placeholder="sk..."
                          className="monospace"
                        />
                      </div>
                      <div className="oss-form-group">
                        <label>Region</label>
                        <input
                          type="text"
                          value={form.region}
                          onChange={e => updateForm('region', e.target.value)}
                          placeholder="us-east-1 或 cn-east-1"
                          className="monospace"
                        />
                      </div>
                      <div className="oss-form-group">
                        <label>Endpoint URL（S3 兼容服务必填，如 MinIO / 七牛 S3 / R2）</label>
                        <input
                          type="text"
                          value={form.endpoint_url}
                          onChange={e => updateForm('endpoint_url', e.target.value)}
                          placeholder="https://xxx.s3.cn-east-1.qiniucs.com"
                          className="monospace"
                        />
                      </div>
                    </>
                  )}
                </>
              )}
              <div className="oss-form-hint">
                💡 保存后配置立即生效，无需重启服务。首次使用建议点「测试连接」验证连通性。
              </div>
            </div>
          )}

          {/* ─── 配置详情（只读模式，展开可见完整 key） ─── */}
          {!editMode && settings.enabled && (
            <>
              <div className="monitor-filters">
                <span className="muted" style={{ fontSize: 12, padding: '6px 4px' }}>当前生效配置</span>
              </div>
              <div className="monitor-list">
                <ConfigRow label="Provider" value={providerLabel} mono />
                <ConfigRow label="Bucket" value={settings.bucket || '—'} mono />
                {settings.region && <ConfigRow label="Region" value={settings.region} mono />}
                {settings.endpoint_url && (
                  <ConfigRow label="Endpoint URL" value={settings.endpoint_url} mono expandable />
                )}
                {settings.domain && (
                  <ConfigRow label="自定义加速域名" value={settings.domain} mono expandable />
                )}
                <ConfigRow
                  label="Access Key"
                  value={settings.access_key_masked || '—'}
                  mono
                  masked
                  full={settings.access_key_masked}
                />
                <ConfigRow
                  label="Secret Key"
                  value={settings.secret_key_masked || '—'}
                  mono
                  masked
                  full={settings.secret_key_masked}
                />
              </div>
            </>
          )}

          {!editMode && !settings.enabled && (
            <div className="empty" style={{ padding: 40 }}>
              <div className="icon">📝</div>
              <div>OSS 未启用。点击「编辑」按钮填写配置并保存即可启用。</div>
            </div>
          )}

          {/* ─── 测试连接结果 ─── */}
          {testResult && (
            <div className={'oss-test-result ' + (testResult.ok ? 'ok' : 'fail')}>
              <div className="oss-test-header">
                <strong>{testResult.ok ? '✓ 连接成功' : '✗ 连接失败'}</strong>
                <span className="muted" style={{ marginLeft: 8 }}>{testResult.latency_ms}ms</span>
              </div>
              {testResult.ok ? (
                <div className="oss-test-grid">
                  <div><span className="muted">对象数：</span><strong>{testResult.object_count}</strong></div>
                  <div><span className="muted">Provider：</span>{testResult.provider}</div>
                  <div><span className="muted">Bucket：</span>{testResult.bucket}</div>
                  {testResult.sample_key && (
                    <div style={{ gridColumn: '1 / -1' }}>
                      <span className="muted">首个对象：</span><code>{testResult.sample_key}</code>
                    </div>
                  )}
                </div>
              ) : (
                <div className="oss-test-error">{testResult.error}</div>
              )}
            </div>
          )}
        </>
      )}
    </>
  )
}

function ConfigRow({ label, value, mono, expandable, masked, full }) {
  const longValue = value && value.length > 60
  const [showFull, setShowFull] = useState(false)
  const isExpanded = showFull
  const display = (masked && !isExpanded) ? value : (full || value)
  return (
    <div className="monitor-row oss-config-row">
      <div className="monitor-row-main">
        <span className="monitor-row-icon">🔧</span>
        <span className="monitor-row-kind">{label}</span>
        <span className="oss-config-value" style={{ fontFamily: mono ? 'ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace' : 'inherit' }}>
          {display || '—'}
        </span>
      </div>
      <div className="monitor-row-actions">
        {(longValue || expandable || masked) && (
          <button
            className="btn ghost"
            onClick={() => setShowFull(s => !s)}
            title={showFull ? '收起' : '展开完整'}
          >
            {showFull ? '✕' : '⤢'}
          </button>
        )}
      </div>
    </div>
  )
}
