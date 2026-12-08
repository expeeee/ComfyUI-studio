import React, { useCallback, useEffect, useRef, useState } from 'react'
import { AssistantChatResponse, AssistantMemoryPlan, AssistantPlan } from './api'

export interface CopilotPhotoContext {
  canvas_image_b64: string | null
  second_image_b64: string | null
  has_mask: boolean
  mask_bbox_hint: string | null
  loadImageOntoCanvas: (b64: string, name: string) => void
}

interface ChatTurn {
  id: string
  role: 'user' | 'assistant'
  text: string
  imageUrl?: string | null
  canvasImageB64?: string | null
  secondImageB64?: string | null
  plan?: AssistantPlan | null
  memoryPlan?: AssistantMemoryPlan | null
  alternatives?: AssistantMemoryPlan[]
  runId?: string | null
}

interface CopilotSidebarProps {
  open: boolean
  onClose: () => void
  studioMode: 'templates' | 'photo' | 'video'
  getPhotoContext?: () => CopilotPhotoContext | null
  onRunStarted: (runId: string, postProcess: string, templateTitle?: string) => void
  onInspectTemplate: (templateId: string) => void
  onOpenPriorities?: () => void
  externalPromptTrigger?: { id: number; prompt: string; forceAutoPilot?: boolean } | null
}

const STRATEGY_BADGE: Record<
  AssistantMemoryPlan['strategy'],
  { label: string; bg: string; border: string; color: string }
> = {
  full_vram: {
    label: '🟢 Fits in GPU VRAM',
    bg: 'rgba(16, 185, 129, 0.14)',
    border: 'rgba(16, 185, 129, 0.4)',
    color: '#34d399',
  },
  hybrid_vram_ram_offload: {
    label: '🟡 Hybrid VRAM + System RAM Offload',
    bg: 'rgba(245, 158, 11, 0.14)',
    border: 'rgba(245, 158, 11, 0.4)',
    color: '#fbbf24',
  },
  missing_models: {
    label: '🔴 Missing Models',
    bg: 'rgba(239, 68, 68, 0.14)',
    border: 'rgba(239, 68, 68, 0.4)',
    color: '#fca5a5',
  },
  insufficient_memory: {
    label: '🔴 Tight Memory',
    bg: 'rgba(239, 68, 68, 0.14)',
    border: 'rgba(239, 68, 68, 0.4)',
    color: '#fca5a5',
  },
}

export const CopilotSidebar: React.FC<CopilotSidebarProps> = ({
  open,
  onClose,
  studioMode,
  getPhotoContext,
  onRunStarted,
  onInspectTemplate,
  onOpenPriorities,
  externalPromptTrigger,
}) => {
  const [assistantProvider, setAssistantProvider] = useState<'strata' | 'lemonade'>('lemonade')
  const [assistantOnline, setAssistantOnline] = useState<boolean | null>(null)
  const [assistantModel, setAssistantModel] = useState<string>('Qwen3.8-27B-GGUF-Q4_K_M')
  const [autoPilot, setAutoPilot] = useState(false)
  const [chatInput, setChatInput] = useState('')
  const [chatAttachedImageB64, setChatAttachedImageB64] = useState<string | null>(null)
  const [chatAttachedImageName, setChatAttachedImageName] = useState<string | null>(null)
  const [chatBusy, setChatBusy] = useState(false)
  const [executingTurnId, setExecutingTurnId] = useState<string | null>(null)
  const [chatTurns, setChatTurns] = useState<ChatTurn[]>([
    {
      id: 'welcome',
      role: 'assistant',
      text: 'I am your ComfyUI Copilot across Templates, Photo & 3D, and Video. Send a prompt or attach a photo — I will select the workflow, verify required models against GPU VRAM + System RAM, and wait for your approval.',
    },
  ])

  const chatFileInputRef = useRef<HTMLInputElement | null>(null)
  const messagesEndRef = useRef<HTMLDivElement | null>(null)
  const lastTriggerIdRef = useRef<number>(0)

  const refreshAssistantStatus = useCallback(() => {
    fetch('/api/assistant/status')
      .then((r) => r.json())
      .then((d) => {
        setAssistantOnline(Boolean(d.online))
        if (d.provider === 'strata' || d.provider === 'lemonade') {
          setAssistantProvider(d.provider)
        }
        if (d.active_model) setAssistantModel(d.active_model)
      })
      .catch(() => setAssistantOnline(false))
  }, [])

  useEffect(() => {
    refreshAssistantStatus()
  }, [refreshAssistantStatus])

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [chatTurns, chatBusy])

  const handleSwitchAssistantProvider = async (nextProvider: 'strata' | 'lemonade') => {
    setAssistantProvider(nextProvider)
    try {
      await fetch('/api/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          ai_engine_provider: nextProvider,
          ai_engine_url: '',
          ai_engine_model: '',
        }),
      })
      refreshAssistantStatus()
    } catch {}
  }

  const handleChatPhotoAttach = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    const reader = new FileReader()
    reader.onload = () => {
      if (typeof reader.result === 'string') {
        setChatAttachedImageB64(reader.result)
        setChatAttachedImageName(file.name)
      }
    }
    reader.readAsDataURL(file)
  }

  const handleSendChat = useCallback(
    async (overrideMessage?: string, forceAutoPilot?: boolean) => {
      const rawMsg = (overrideMessage ?? chatInput).trim()
      const attachedB64 = overrideMessage ? null : chatAttachedImageB64
      const attachedName = overrideMessage ? null : chatAttachedImageName
      const msg = rawMsg || (attachedB64 ? 'Edit or analyze this attached photo' : '')
      if (!msg || chatBusy) return

      if (!overrideMessage) {
        setChatInput('')
        setChatAttachedImageB64(null)
        setChatAttachedImageName(null)
      }

      const photoCtx = getPhotoContext ? getPhotoContext() : null
      const existingCanvasB64 = studioMode === 'photo' ? photoCtx?.canvas_image_b64 || null : null
      let effectiveCanvasB64 = existingCanvasB64
      const effectiveSecondB64 = studioMode === 'photo' ? photoCtx?.second_image_b64 || null : null

      if (attachedB64) {
        effectiveCanvasB64 = attachedB64
        if (studioMode === 'photo' && photoCtx) {
          photoCtx.loadImageOntoCanvas(attachedB64, attachedName || 'Attached Photo')
        }
      }

      const userTurn: ChatTurn = {
        id: `u-${Date.now()}`,
        role: 'user',
        text: msg,
        imageUrl: attachedB64,
      }
      setChatTurns((prev) => [...prev, userTurn])
      setChatBusy(true)

      try {
        const payload = {
          message: msg,
          history: chatTurns.slice(-4).map((t) => ({ role: t.role, content: t.text })),
          canvas_image_b64: effectiveCanvasB64,
          second_image_b64: effectiveSecondB64,
          has_mask: studioMode === 'photo' ? Boolean(photoCtx?.has_mask) : false,
          mask_bbox_hint: studioMode === 'photo' ? photoCtx?.mask_bbox_hint || null : null,
          auto_pilot: forceAutoPilot ?? autoPilot,
          studio_mode: studioMode,
        }
        const res = await fetch('/api/assistant/chat', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        })
        const data: AssistantChatResponse = await res.json()

        const assistantTurn: ChatTurn = {
          id: `a-${Date.now()}`,
          role: 'assistant',
          text: data.reply,
          canvasImageB64: effectiveCanvasB64,
          secondImageB64: effectiveSecondB64,
          plan: data.plan,
          memoryPlan: data.memory_plan || null,
          alternatives: data.alternatives || [],
          runId: data.run?.id || null,
        }
        setChatTurns((prev) => [...prev, assistantTurn])

        if (data.run?.id) {
          onRunStarted(
            data.run.id,
            data.plan?.post_process || 'replace_canvas',
            data.run.template_title,
          )
        }
      } catch (err) {
        setChatTurns((prev) => [
          ...prev,
          {
            id: `err-${Date.now()}`,
            role: 'assistant',
            text: `Failed to reach AI Copilot: ${String(err)}`,
          },
        ])
      } finally {
        setChatBusy(false)
      }
    },
    [
      chatInput,
      chatAttachedImageB64,
      chatAttachedImageName,
      chatBusy,
      getPhotoContext,
      studioMode,
      chatTurns,
      autoPilot,
      onRunStarted,
    ],
  )

  useEffect(() => {
    if (
      externalPromptTrigger &&
      externalPromptTrigger.id !== lastTriggerIdRef.current &&
      externalPromptTrigger.prompt.trim()
    ) {
      lastTriggerIdRef.current = externalPromptTrigger.id
      handleSendChat(externalPromptTrigger.prompt, externalPromptTrigger.forceAutoPilot)
    }
  }, [externalPromptTrigger, handleSendChat])

  const handleSelectAlternative = (turnId: string, alt: AssistantMemoryPlan) => {
    setChatTurns((prev) =>
      prev.map((t) => {
        if (t.id !== turnId || !t.plan) return t
        const prevPrimary = t.memoryPlan
        const nextAlts = (t.alternatives || []).filter((a) => a.template_id !== alt.template_id)
        if (prevPrimary) nextAlts.push(prevPrimary)
        return {
          ...t,
          plan: { ...t.plan, template_id: alt.template_id },
          memoryPlan: alt,
          alternatives: nextAlts,
        }
      }),
    )
  }

  const handleApproveAndRun = async (
    turn: ChatTurn,
    freeVramFirst = false,
  ) => {
    const plan = turn.plan
    if (!plan?.template_id || executingTurnId) return
    setExecutingTurnId(turn.id)
    try {
      const photoCtx = getPhotoContext ? getPhotoContext() : null
      const canvasB64 =
        turn.canvasImageB64 !== undefined
          ? turn.canvasImageB64
          : studioMode === 'photo'
            ? photoCtx?.canvas_image_b64 || null
            : null
      const secondB64 =
        turn.secondImageB64 !== undefined
          ? turn.secondImageB64
          : studioMode === 'photo'
            ? photoCtx?.second_image_b64 || null
            : null
      const res = await fetch('/api/assistant/execute', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          template_id: plan.template_id,
          prompt: plan.prompt,
          canvas_image_b64: canvasB64,
          second_image_b64: secondB64,
          free_vram_first: freeVramFirst,
        }),
      })
      const data = await res.json()
      if (!res.ok) {
        throw new Error(data.detail || 'Execution failed')
      }
      if (data.run?.id) {
        setChatTurns((prev) =>
          prev.map((t) => (t.id === turn.id ? { ...t, runId: data.run.id } : t)),
        )
        onRunStarted(data.run.id, plan.post_process || 'replace_canvas', data.run.template_title)
      }
    } catch (err) {
      setChatTurns((prev) => [
        ...prev,
        {
          id: `exec-err-${Date.now()}`,
          role: 'assistant',
          text: `Execution error: ${err instanceof Error ? err.message : String(err)}`,
        },
      ])
    } finally {
      setExecutingTurnId(null)
    }
  }

  if (!open) return null

  return (
    <aside
      style={{
        width: 360,
        flexShrink: 0,
        borderLeft: '1px solid var(--border-color, var(--border))',
        background: 'var(--bg-panel)',
        display: 'flex',
        flexDirection: 'column',
        overflow: 'hidden',
      }}
    >
      <input
        ref={chatFileInputRef}
        type="file"
        accept="image/*"
        style={{ display: 'none' }}
        onChange={handleChatPhotoAttach}
      />

      {/* Header */}
      <div
        style={{
          padding: '0.7rem 0.8rem',
          borderBottom: '1px solid var(--border-color, var(--border))',
          display: 'flex',
          flexDirection: 'column',
          gap: '0.45rem',
        }}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
          <div style={{ fontWeight: 700, fontSize: '0.84rem' }}>
            🤖 {assistantProvider === 'strata' ? 'Strata' : 'Lemonade'} Copilot
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <select
              value={assistantProvider}
              onChange={(e) =>
                handleSwitchAssistantProvider(e.target.value as 'strata' | 'lemonade')
              }
              title="Switch AI Assistant Provider (Strata / Lemonade)"
              style={{
                fontSize: '0.68rem',
                padding: '0.12rem 0.35rem',
                borderRadius: 6,
                border: '1px solid var(--border-color, var(--border))',
                background: '#0f172a',
                color: 'var(--text-main)',
                cursor: 'pointer',
              }}
            >
              <option value="strata">Strata</option>
              <option value="lemonade">Lemonade</option>
            </select>
            <span
              style={{
                fontSize: '0.66rem',
                padding: '0.1rem 0.4rem',
                borderRadius: 999,
                background: assistantOnline
                  ? 'rgba(16, 185, 129, 0.16)'
                  : 'rgba(245, 158, 11, 0.16)',
                color: assistantOnline ? '#34d399' : '#fbbf24',
              }}
            >
              {assistantOnline ? '🟢 Online' : '🟡 Local'}
            </span>
            {onOpenPriorities && (
              <button
                type="button"
                className="chip"
                style={{ padding: '0.1rem 0.38rem', fontSize: '0.68rem' }}
                onClick={onOpenPriorities}
                title="Configure Model Priorities, VRAM & Speed"
              >
                🎛️
              </button>
            )}
            <button
              type="button"
              className="chip"
              style={{ padding: '0.1rem 0.4rem', fontSize: '0.68rem' }}
              onClick={onClose}
              title="Minimize Copilot Sidebar"
            >
              »
            </button>
          </div>
        </div>

        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            fontSize: '0.7rem',
            color: 'var(--text-muted)',
          }}
        >
          <span
            title={`${studioMode.toUpperCase()} mode · ${assistantModel}`}
            style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
          >
            {studioMode === 'templates'
              ? 'Templates'
              : studioMode === 'video'
                ? 'Video Studio'
                : 'Photo & 3D'}{' '}
            · {assistantModel}
          </span>
          <div style={{ display: 'flex', gap: 4 }}>
            <button
              type="button"
              className={`chip ${!autoPilot ? 'active' : ''}`}
              style={{ padding: '0.1rem 0.4rem', fontSize: '0.66rem' }}
              onClick={() => setAutoPilot(false)}
              title="Analyze models & VRAM first, then wait for approval"
            >
              🧭 Approve
            </button>
            <button
              type="button"
              className={`chip ${autoPilot ? 'active' : ''}`}
              style={{ padding: '0.1rem 0.4rem', fontSize: '0.66rem' }}
              onClick={() => setAutoPilot(true)}
              title="Run automatically without waiting for approval"
            >
              ⚡ Auto
            </button>
          </div>
        </div>

        {studioMode === 'photo' && (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.28rem' }}>
            <button
              type="button"
              className="chip"
              style={{ fontSize: '0.66rem', padding: '0.14rem 0.42rem' }}
              onClick={() =>
                handleSendChat(
                  'Isolate the main character in the foreground and remove the background cleanly',
                )
              }
            >
              🧍 Isolate
            </button>
            <button
              type="button"
              className="chip"
              style={{ fontSize: '0.66rem', padding: '0.14rem 0.42rem' }}
              onClick={() => handleSendChat('Remove the background and output a clean PNG')}
            >
              ✂️ Remove BG
            </button>
            <button
              type="button"
              className="chip"
              style={{ fontSize: '0.66rem', padding: '0.14rem 0.42rem' }}
              onClick={() =>
                handleSendChat('Convert this subject into a textured 3D model and render it')
              }
            >
              🧊 3D + Texture
            </button>
            <button
              type="button"
              className="chip"
              style={{ fontSize: '0.66rem', padding: '0.14rem 0.42rem' }}
              onClick={() =>
                handleSendChat(
                  'Enhance lighting, skin texture, and cinematic clarity while preserving the subject',
                )
              }
            >
              ✨ Enhance
            </button>
          </div>
        )}
      </div>

      {/* Chat Messages */}
      <div
        style={{
          flex: 1,
          overflowY: 'auto',
          padding: '0.7rem',
          display: 'flex',
          flexDirection: 'column',
          gap: '0.6rem',
        }}
      >
        {chatTurns.map((turn) => {
          const mp = turn.memoryPlan
          const badge = mp ? STRATEGY_BADGE[mp.strategy] : null
          return (
            <div
              key={turn.id}
              style={{
                alignSelf: turn.role === 'user' ? 'flex-end' : 'flex-start',
                maxWidth: '94%',
                padding: '0.52rem 0.68rem',
                borderRadius: 10,
                fontSize: '0.76rem',
                lineHeight: 1.45,
                background:
                  turn.role === 'user'
                    ? 'rgba(99, 102, 241, 0.25)'
                    : 'rgba(15, 23, 42, 0.85)',
                border: '1px solid var(--border-color, var(--border))',
              }}
            >
              {turn.imageUrl && (
                <img
                  src={turn.imageUrl}
                  alt="Attached"
                  style={{
                    display: 'block',
                    maxWidth: '100%',
                    maxHeight: 140,
                    borderRadius: 6,
                    marginBottom: '0.35rem',
                    objectFit: 'contain',
                  }}
                />
              )}
              <div>{turn.text}</div>

              {turn.plan && turn.plan.action === 'execute' && turn.plan.template_id && (
                <div
                  style={{
                    marginTop: '0.45rem',
                    padding: '0.5rem 0.55rem',
                    borderRadius: 8,
                    background: 'rgba(30, 41, 59, 0.85)',
                    border: '1px solid rgba(99, 102, 241, 0.35)',
                    fontSize: '0.7rem',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: '0.35rem',
                  }}
                >
                  <div style={{ fontWeight: 700, color: '#a5b4fc' }}>
                    🎯 {mp?.template_title || turn.plan.template_id}
                  </div>
                  <div style={{ color: 'var(--text-muted)' }}>
                    &ldquo;{turn.plan.prompt}&rdquo;
                  </div>

                  {mp && (
                    <div
                      style={{
                        padding: '0.4rem 0.45rem',
                        borderRadius: 6,
                        background: 'rgba(15, 23, 42, 0.7)',
                        border: '1px solid rgba(51, 65, 85, 0.8)',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: '0.28rem',
                      }}
                    >
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                        {badge && (
                          <span
                            style={{
                              alignSelf: 'flex-start',
                              padding: '0.12rem 0.42rem',
                              borderRadius: 999,
                              fontSize: '0.66rem',
                              fontWeight: 700,
                              background: badge.bg,
                              border: `1px solid ${badge.border}`,
                              color: badge.color,
                            }}
                          >
                            {badge.label}
                          </span>
                        )}
                        {mp.already_loaded && (
                          <span
                            style={{
                              alignSelf: 'flex-start',
                              padding: '0.12rem 0.42rem',
                              borderRadius: 999,
                              fontSize: '0.66rem',
                              fontWeight: 700,
                              background: 'rgba(56, 189, 248, 0.16)',
                              border: '1px solid rgba(56, 189, 248, 0.45)',
                              color: '#38bdf8',
                            }}
                          >
                            ⚡ Warm / Already Loaded
                          </span>
                        )}
                        {(mp.verified_runs || 0) > 0 && (
                          <span
                            style={{
                              alignSelf: 'flex-start',
                              padding: '0.12rem 0.42rem',
                              borderRadius: 999,
                              fontSize: '0.66rem',
                              fontWeight: 700,
                              background: 'rgba(16, 185, 129, 0.14)',
                              border: '1px solid rgba(16, 185, 129, 0.35)',
                              color: '#6ee7b7',
                            }}
                          >
                            ✅ Verified ({mp.verified_runs})
                          </span>
                        )}
                        {(mp.verified_runs || 0) === 0 && (mp.failed_runs || 0) > 0 && (
                          <span
                            style={{
                              alignSelf: 'flex-start',
                              padding: '0.12rem 0.42rem',
                              borderRadius: 999,
                              fontSize: '0.66rem',
                              fontWeight: 700,
                              background: 'rgba(239, 68, 68, 0.14)',
                              border: '1px solid rgba(239, 68, 68, 0.35)',
                              color: '#fca5a5',
                            }}
                          >
                            ⚠️ Failed before ({mp.failed_runs})
                          </span>
                        )}
                      </div>

                      <div style={{ fontSize: '0.67rem', color: '#cbd5e1' }}>
                        <strong>VRAM:</strong> {mp.vram_free_gb} / {mp.vram_total_gb} GB free ·{' '}
                        <strong>RAM:</strong> {mp.ram_free_gb} / {mp.ram_total_gb} GB free
                        {mp.speed_label ? ` · ${mp.speed_label}` : ''}
                      </div>

                      {mp.models.length > 0 && (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                          <div style={{ fontSize: '0.66rem', color: '#94a3b8', fontWeight: 600 }}>
                            Models ({mp.total_model_gb} GB est.):
                          </div>
                          {mp.models.slice(0, 4).map((m) => (
                            <div
                              key={`${m.directory}/${m.name}`}
                              style={{
                                display: 'flex',
                                justifyContent: 'space-between',
                                gap: 6,
                                fontSize: '0.65rem',
                                color: m.installed ? '#cbd5e1' : '#fca5a5',
                              }}
                            >
                              <span
                                style={{
                                  overflow: 'hidden',
                                  textOverflow: 'ellipsis',
                                  whiteSpace: 'nowrap',
                                }}
                                title={`${m.directory}/${m.name}`}
                              >
                                {m.installed ? '✓' : '✕'} {m.name}
                              </span>
                              <span style={{ flexShrink: 0, color: '#94a3b8' }}>
                                {m.size_gb ? `${m.size_gb} GB` : m.installed ? 'Ready' : 'Missing'}
                              </span>
                            </div>
                          ))}
                        </div>
                      )}

                      <div style={{ fontSize: '0.66rem', color: '#94a3b8', lineHeight: 1.35 }}>
                        {mp.note}
                      </div>
                    </div>
                  )}

                  {turn.runId ? (
                    <div style={{ fontSize: '0.68rem', color: '#34d399', fontWeight: 600 }}>
                      ✓ Queued / Running ({turn.runId.slice(0, 8)})
                    </div>
                  ) : (
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 2 }}>
                      <button
                        type="button"
                        className="btn btn-primary"
                        disabled={
                          Boolean(executingTurnId) || mp?.feasibility === 'missing_models'
                        }
                        style={{ padding: '0.22rem 0.55rem', fontSize: '0.68rem' }}
                        onClick={() => handleApproveAndRun(turn, false)}
                      >
                        {executingTurnId === turn.id ? '⏳ Starting...' : '✅ Approve & Run'}
                      </button>

                      {mp?.recommend_free_vram && (
                        <button
                          type="button"
                          className="chip"
                          disabled={
                            Boolean(executingTurnId) || mp?.feasibility === 'missing_models'
                          }
                          style={{ padding: '0.22rem 0.5rem', fontSize: '0.68rem' }}
                          onClick={() => handleApproveAndRun(turn, true)}
                          title="Unload cached ComfyUI models from VRAM first, then run with RAM offload"
                        >
                          🧹 Free VRAM &amp; Run
                        </button>
                      )}

                      <button
                        type="button"
                        className="chip"
                        style={{ padding: '0.22rem 0.5rem', fontSize: '0.68rem' }}
                        onClick={() => onInspectTemplate(turn.plan!.template_id!)}
                      >
                        📋 Templates
                      </button>
                    </div>
                  )}

                  {!turn.runId && turn.alternatives && turn.alternatives.length > 0 && (
                    <div
                      style={{
                        marginTop: 4,
                        paddingTop: 6,
                        borderTop: '1px solid rgba(51, 65, 85, 0.7)',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 4,
                      }}
                    >
                      <div style={{ fontSize: '0.64rem', color: '#94a3b8', fontWeight: 600 }}>
                        Alternative Models / Workflows:
                      </div>
                      {turn.alternatives.map((alt) => (
                        <div
                          key={alt.template_id}
                          style={{
                            display: 'flex',
                            justifyContent: 'space-between',
                            alignItems: 'center',
                            gap: 6,
                            padding: '0.25rem 0.4rem',
                            borderRadius: 6,
                            background: 'rgba(15, 23, 42, 0.55)',
                            border: '1px solid rgba(51, 65, 85, 0.6)',
                            fontSize: '0.65rem',
                          }}
                        >
                          <div style={{ minWidth: 0 }}>
                            <div
                              style={{
                                color: '#e2e8f0',
                                fontWeight: 600,
                                overflow: 'hidden',
                                textOverflow: 'ellipsis',
                                whiteSpace: 'nowrap',
                              }}
                              title={alt.template_title}
                            >
                              {alt.template_title}
                            </div>
                            <div style={{ color: '#94a3b8', fontSize: '0.62rem' }}>
                              ~{alt.estimated_vram_gb || alt.total_model_gb} GB VRAM
                              {alt.speed_label ? ` · ${alt.speed_label}` : ''}
                              {(alt.verified_runs || 0) > 0
                                ? ` · ✅ Verified (${alt.verified_runs})`
                                : (alt.failed_runs || 0) > 0
                                  ? ` · ⚠️ Failed (${alt.failed_runs})`
                                  : ' · Untested'}
                              {alt.already_loaded ? ' · ⚡ Warm' : ''}
                            </div>
                          </div>
                          <button
                            type="button"
                            className="chip"
                            style={{ padding: '0.14rem 0.4rem', fontSize: '0.64rem', flexShrink: 0 }}
                            onClick={() => handleSelectAlternative(turn.id, alt)}
                          >
                            Use
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          )
        })}
        {chatBusy && (
          <div style={{ fontSize: '0.72rem', color: 'var(--text-muted)' }}>
            🤖 Analyzing prompt, models, VRAM &amp; System RAM...
          </div>
        )}
        <div ref={messagesEndRef} />
      </div>

      {/* Attachment Preview */}
      {chatAttachedImageB64 && (
        <div
          style={{
            padding: '0.35rem 0.6rem',
            borderTop: '1px solid var(--border-color, var(--border))',
            background: 'rgba(30, 41, 59, 0.65)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '0.5rem',
            fontSize: '0.72rem',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.45rem', minWidth: 0 }}>
            <img
              src={chatAttachedImageB64}
              alt="Attached preview"
              style={{ width: 28, height: 28, borderRadius: 4, objectFit: 'cover' }}
            />
            <span
              style={{
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
                color: '#cbd5e1',
              }}
            >
              {chatAttachedImageName || 'Attached photo'}
            </span>
          </div>
          <button
            type="button"
            className="chip"
            style={{ padding: '0.08rem 0.35rem', fontSize: '0.68rem' }}
            onClick={() => {
              setChatAttachedImageB64(null)
              setChatAttachedImageName(null)
            }}
          >
            ✕
          </button>
        </div>
      )}

      {/* Chat Input */}
      <form
        onSubmit={(e) => {
          e.preventDefault()
          handleSendChat()
        }}
        style={{
          padding: '0.6rem',
          borderTop: '1px solid var(--border-color, var(--border))',
          display: 'flex',
          gap: '0.35rem',
          alignItems: 'center',
        }}
      >
        <button
          type="button"
          className="chip"
          title="Attach Photo to chat"
          onClick={() => chatFileInputRef.current?.click()}
          style={{ padding: '0.38rem 0.5rem', fontSize: '0.76rem', flexShrink: 0 }}
        >
          📎
        </button>
        <input
          type="text"
          className="search-input"
          placeholder={
            studioMode === 'video'
              ? 'Describe a video to generate or animate...'
              : studioMode === 'templates'
                ? 'Ask Copilot to pick & check a workflow...'
                : 'Ask Copilot to generate, edit, or attach photo...'
          }
          value={chatInput}
          onChange={(e) => setChatInput(e.target.value)}
          style={{ flex: 1, fontSize: '0.76rem' }}
        />
        <button
          type="submit"
          className="btn btn-primary"
          disabled={chatBusy || (!chatInput.trim() && !chatAttachedImageB64)}
          style={{ fontSize: '0.76rem', padding: '0.38rem 0.7rem' }}
        >
          Send
        </button>
      </form>
    </aside>
  )
}
