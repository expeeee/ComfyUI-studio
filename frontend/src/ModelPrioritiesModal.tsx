import React, { useEffect, useState } from 'react'
import { ModelPriorityCategory } from './api'

interface ModelPrioritiesPanelProps {
  compact?: boolean
  onSelectTemplate?: (templateId: string) => void
}

export const ModelPrioritiesPanel: React.FC<ModelPrioritiesPanelProps> = ({
  compact = false,
  onSelectTemplate,
}) => {
  const [categories, setCategories] = useState<ModelPriorityCategory[]>([])
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [statusMsg, setStatusMsg] = useState<string | null>(null)

  const [loadError, setLoadError] = useState<string | null>(null)

  const loadPriorities = async () => {
    setLoading(true)
    setLoadError(null)
    try {
      const res = await fetch('/api/assistant/priorities')
      if (res.ok) {
        const data = await res.json()
        setCategories(data.categories || [])
      } else {
        setLoadError(`Backend returned HTTP ${res.status}. Restart comfyui-studio.service to load the updated API.`)
      }
    } catch (err) {
      setLoadError(`Failed to load model priorities: ${String(err)}`)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    setStatusMsg(null)
    loadPriorities()
  }, [])

  const moveModel = (categoryId: string, index: number, delta: number) => {
    setCategories((prev) =>
      prev.map((cat) => {
        if (cat.category !== categoryId) return cat
        const nextIdx = index + delta
        if (nextIdx < 0 || nextIdx >= cat.models.length) return cat
        const nextModels = [...cat.models]
        const [item] = nextModels.splice(index, 1)
        nextModels.splice(nextIdx, 0, item)
        return {
          ...cat,
          models: nextModels.map((m, i) => ({ ...m, rank: i + 1 })),
        }
      }),
    )
  }

  const makeTopPriority = (categoryId: string, index: number) => {
    if (index <= 0) return
    setCategories((prev) =>
      prev.map((cat) => {
        if (cat.category !== categoryId) return cat
        const nextModels = [...cat.models]
        const [item] = nextModels.splice(index, 1)
        nextModels.unshift(item)
        return {
          ...cat,
          models: nextModels.map((m, i) => ({ ...m, rank: i + 1 })),
        }
      }),
    )
  }

  const handleSave = async () => {
    setSaving(true)
    setStatusMsg(null)
    try {
      const priorities: Record<string, string[]> = {}
      for (const cat of categories) {
        priorities[cat.category] = cat.models.map((m) => m.template_id)
      }
      const res = await fetch('/api/assistant/priorities', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ priorities }),
      })
      if (res.ok) {
        const data = await res.json()
        setCategories(data.categories || [])
        setStatusMsg('Saved! Copilot will pick #1 models first.')
      } else {
        setStatusMsg('Failed to save priorities.')
      }
    } catch (err) {
      setStatusMsg(`Error: ${String(err)}`)
    } finally {
      setSaving(false)
    }
  }

  const handleReset = async () => {
    setSaving(true)
    setStatusMsg(null)
    try {
      const res = await fetch('/api/assistant/priorities', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ priorities: {} }),
      })
      if (res.ok) {
        const data = await res.json()
        setCategories(data.categories || [])
        setStatusMsg('Reset to default model priorities.')
      }
    } finally {
      setSaving(false)
    }
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '0.75rem' }}>
      {loading ? (
        <div style={{ padding: '1.5rem', textAlign: 'center', color: 'var(--text-muted)', fontSize: '0.8rem' }}>
          Loading model categories &amp; VRAM estimates...
        </div>
      ) : loadError ? (
        <div
          style={{
            padding: '0.75rem',
            borderRadius: 8,
            background: 'rgba(239, 68, 68, 0.14)',
            border: '1px solid rgba(239, 68, 68, 0.4)',
            color: '#fca5a5',
            fontSize: '0.76rem',
          }}
        >
          {loadError}
        </div>
      ) : (
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: compact ? '1fr' : 'repeat(auto-fit, minmax(360px, 1fr))',
            gap: '0.75rem',
          }}
        >
          {categories.map((cat) => (
            <div
              key={cat.category}
              style={{
                border: '1px solid var(--border-color, #334155)',
                borderRadius: 10,
                padding: '0.65rem',
                background: 'rgba(15, 23, 42, 0.55)',
                display: 'flex',
                flexDirection: 'column',
                gap: '0.45rem',
              }}
            >
              <div style={{ fontWeight: 700, fontSize: '0.8rem', color: '#a5b4fc' }}>
                {cat.label}
              </div>
              {cat.models.map((m, idx) => (
                <div
                  key={m.template_id}
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    gap: '0.4rem',
                    padding: '0.45rem 0.55rem',
                    borderRadius: 8,
                    background: idx === 0 ? 'rgba(56, 189, 248, 0.1)' : 'rgba(9, 13, 22, 0.6)',
                    border:
                      idx === 0
                        ? '1px solid rgba(56, 189, 248, 0.45)'
                        : '1px solid rgba(51, 65, 85, 0.6)',
                  }}
                >
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap' }}>
                      <span
                        style={{
                          fontSize: '0.66rem',
                          fontWeight: 800,
                          padding: '0.06rem 0.34rem',
                          borderRadius: 4,
                          background: idx === 0 ? '#0284c7' : '#334155',
                          color: '#fff',
                        }}
                      >
                        #{idx + 1}
                      </span>
                      <button
                        type="button"
                        onClick={() => onSelectTemplate?.(m.template_id)}
                        style={{
                          background: 'none',
                          border: 'none',
                          padding: 0,
                          textAlign: 'left',
                          fontWeight: 600,
                          fontSize: '0.74rem',
                          color: '#f8fafc',
                          cursor: onSelectTemplate ? 'pointer' : 'default',
                        }}
                        title={onSelectTemplate ? `Inspect ${m.template_id}` : m.title}
                      >
                        {m.title}
                      </button>
                    </div>
                    <div
                      style={{
                        display: 'flex',
                        flexWrap: 'wrap',
                        gap: 6,
                        marginTop: 3,
                        fontSize: '0.66rem',
                        color: '#94a3b8',
                      }}
                    >
                      <span>💾 ~{m.estimated_vram_gb} GB VRAM</span>
                      <span>{m.speed_label}</span>
                      {m.already_loaded && <span style={{ color: '#38bdf8' }}>⚡ Warm</span>}
                      {m.verified_runs > 0 && (
                        <span style={{ color: '#34d399' }}>✅ Verified ({m.verified_runs})</span>
                      )}
                      {m.verified_runs === 0 && m.failed_runs > 0 && (
                        <span style={{ color: '#fca5a5' }}>⚠️ Failed ({m.failed_runs})</span>
                      )}
                      {!m.installed && <span style={{ color: '#fca5a5' }}>Missing</span>}
                    </div>
                  </div>

                  <div style={{ display: 'flex', gap: 3, flexShrink: 0 }}>
                    {idx > 0 && (
                      <button
                        type="button"
                        className="chip"
                        style={{ padding: '0.14rem 0.34rem', fontSize: '0.64rem' }}
                        onClick={() => makeTopPriority(cat.category, idx)}
                        title="Set as #1 priority"
                      >
                        #1
                      </button>
                    )}
                    <button
                      type="button"
                      className="chip"
                      disabled={idx === 0}
                      style={{ padding: '0.14rem 0.32rem', fontSize: '0.66rem' }}
                      onClick={() => moveModel(cat.category, idx, -1)}
                      title="Move up"
                    >
                      ↑
                    </button>
                    <button
                      type="button"
                      className="chip"
                      disabled={idx === cat.models.length - 1}
                      style={{ padding: '0.14rem 0.32rem', fontSize: '0.66rem' }}
                      onClick={() => moveModel(cat.category, idx, 1)}
                      title="Move down"
                    >
                      ↓
                    </button>
                  </div>
                </div>
              ))}
            </div>
          ))}
        </div>
      )}

      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <div style={{ fontSize: '0.72rem', color: '#34d399' }}>{statusMsg || ''}</div>
        <div style={{ display: 'flex', gap: 6 }}>
          <button type="button" className="btn btn-secondary" style={{ fontSize: '0.74rem', padding: '0.32rem 0.65rem' }} disabled={saving} onClick={handleReset}>
            Reset
          </button>
          <button type="button" className="btn btn-primary" style={{ fontSize: '0.74rem', padding: '0.32rem 0.75rem' }} disabled={saving} onClick={handleSave}>
            {saving ? 'Saving...' : 'Save Priorities'}
          </button>
        </div>
      </div>
    </div>
  )
}

interface ModelPrioritiesModalProps {
  open: boolean
  onClose: () => void
}

export const ModelPrioritiesModal: React.FC<ModelPrioritiesModalProps> = ({ open, onClose }) => {
  if (!open) return null

  return (
    <div
      onClick={onClose}
      style={{
        position: 'fixed',
        inset: 0,
        background: 'rgba(0,0,0,0.75)',
        zIndex: 110,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '1rem',
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          width: '100%',
          maxWidth: 860,
          maxHeight: '88vh',
          overflowY: 'auto',
          background: 'var(--bg-panel, #0f172a)',
          border: '1px solid var(--border-color, #334155)',
          borderRadius: 14,
          padding: '1.2rem 1.4rem',
          display: 'flex',
          flexDirection: 'column',
          gap: '1rem',
        }}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <div>
            <h2 style={{ margin: 0, fontSize: '1.08rem' }}>
              🎛️ Model Priorities, VRAM &amp; Speed by Category
            </h2>
            <p style={{ margin: '0.2rem 0 0', fontSize: '0.78rem', color: 'var(--text-muted)' }}>
              Order your preferred models per task type. Copilot prioritizes #1 models (while still
              checking live VRAM, System RAM, and past run success).
            </p>
          </div>
          <button type="button" className="chip" onClick={onClose}>
            ✕ Close
          </button>
        </div>

        <ModelPrioritiesPanel />
      </div>
    </div>
  )
}
