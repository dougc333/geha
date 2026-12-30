import type { AgentEvent, BillOfLadingLayout, DemoDocument, PageComparison, SavedRun, VisionProvider } from './types'

function docSlug(document: string): string {
  return document.replace(/[^a-zA-Z0-9._-]+/g, '__')
}

// Saved files sit beside index.html, which is not always at the top of the host: GitHub Pages serves the site
// from /geha/document-ingestion/. The saved JSON still says /saved/..., so put the site's own path in front.
const savedUrl = (path: string): string => `${import.meta.env.BASE_URL}${path.slice(1)}`

export class RunClient {
  private source?: EventSource
  private replayTimers: number[] = []
  private staticMode = (import.meta.env.VITE_STATIC_DEMO ?? 'true') !== 'false'
  private modePromise?: Promise<boolean>

  private ensureMode(): Promise<boolean> {
    if (!this.modePromise) {
      this.modePromise = this.detectMode()
    }
    return this.modePromise
  }

  private async detectMode(): Promise<boolean> {
    if (import.meta.env.VITE_STATIC_DEMO === 'true') {
      this.staticMode = true
      return true
    }
    if (import.meta.env.VITE_STATIC_DEMO === 'false') {
      this.staticMode = false
      return false
    }
    // Auto-detect: if live /api/health responds with JSON, use live backend; otherwise use static saved replay
    try {
      const res = await fetch('/api/health')
      if (res.ok && (res.headers.get('content-type') ?? '').includes('application/json')) {
        this.staticMode = false
        return false
      }
    } catch {
      // No live backend reachable -> static saved replay mode (e.g., Vercel)
    }
    this.staticMode = true
    return true
  }

  async health(): Promise<{
    ready: boolean
    nous_ready: boolean
    openai_ready: boolean
    model: string
    nous_model: string
    server_instance_id: string
    build_revision: string
  }> {
    const isStatic = await this.ensureMode()
    if (isStatic) {
      return {
        ready: true,
        nous_ready: true,
        openai_ready: true,
        model: 'claude-sonnet-5-5 (mock · saved data)',
        nous_model: 'qwen/qwen3-vl-235b-a22b-instruct (mock · saved data)',
        server_instance_id: 'static-vercel-replay',
        build_revision: 'saved-runs-v1',
      }
    }
    const response = await fetch('/api/health')
    if (!response.ok) throw new Error(`Health check failed (${response.status})`)
    return response.json()
  }

  async documents(): Promise<{ documents: DemoDocument[]; default: string }> {
    const isStatic = await this.ensureMode()
    if (isStatic) {
      const res = await fetch(savedUrl('/saved/documents.json'))
      if (!res.ok) throw new Error(`Could not load saved documents (${res.status})`)
      return res.json()
    }
    const response = await fetch('/api/documents')
    if (!response.ok) throw new Error(`Could not load demo documents (${response.status})`)
    return response.json()
  }

  async start(
    document: string,
    provider: VisionProvider,
    layout: BillOfLadingLayout,
    sourceRunId?: string,
  ): Promise<{ run_id: string; events: string; layout: BillOfLadingLayout }> {
    const isStatic = await this.ensureMode()
    if (isStatic) {
      const slug = docSlug(document)
      return {
        run_id: `sim-${provider}-${Date.now()}`,
        events: savedUrl(`/saved/events/${slug}.json`),
        layout,
      }
    }
    const response = await fetch('/api/runs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        delay_seconds: 5,
        document,
        provider,
        layout,
        ...(sourceRunId ? { source_run_id: sourceRunId } : {}),
      }),
    })
    const payload = await response.json().catch(() => ({}))
    if (!response.ok) throw new Error(payload.error ?? `Could not start run (${response.status})`)
    return payload
  }

  async previous(document: string): Promise<{
    available: boolean
    run_id?: string
    pages: Record<number, PageComparison>
    runs: SavedRun[]
  }> {
    const isStatic = await this.ensureMode()
    if (isStatic) {
      const slug = docSlug(document)
      const res = await fetch(savedUrl(`/saved/previous/${slug}.json`))
      if (!res.ok) return { available: false, pages: {}, runs: [] }
      return res.json()
    }
    const response = await fetch(`/api/previous-run?document=${encodeURIComponent(document)}`)
    if (!response.ok) throw new Error(`Could not load previous run (${response.status})`)
    return response.json()
  }

  async trace(document: string, runId: string): Promise<{
    run_id: string
    source: string
    events: AgentEvent[]
  }> {
    const isStatic = await this.ensureMode()
    if (isStatic) {
      const res = await fetch(savedUrl(`/saved/traces/${docSlug(document)}__${docSlug(runId)}.json`))
      if (!res.ok) return { run_id: runId, source: 'static', events: [] }
      return res.json()
    }
    const response = await fetch(`/api/runs/${encodeURIComponent(runId)}/trace?document=${encodeURIComponent(document)}`)
    if (!response.ok) return { run_id: runId, source: 'none', events: [] }
    return response.json()
  }

  async bendamustineCodeSpec(): Promise<{
    python_path: string
    python_code: string
    spec_path: string
    spec_json: string
  }> {
    const isStatic = await this.ensureMode()
    const url = isStatic ? savedUrl('/saved/bendamustine-code-spec.json') : '/api/bendamustine-code-spec'
    const res = await fetch(url)
    if (!res.ok) throw new Error(`Could not load Bendamustine code/spec (${res.status})`)
    return res.json()
  }

  stream(
    url: string,
    onEvent: (event: AgentEvent) => void,
    onEnd: () => void,
    onError: (error: Error) => void,
  ): void {
    this.close()
    if (this.staticMode || url.endsWith('.json')) {
      void fetch(url)
        .then((res) => {
          if (!res.ok) throw new Error(`Could not load saved replay events (${res.status})`)
          return res.json() as Promise<AgentEvent[]>
        })
        .then((events) => {
          events.forEach((ev, idx) => {
            const timer = window.setTimeout(() => {
              onEvent({ ...ev, at: new Date().toISOString() })
              if (idx === events.length - 1) {
                onEnd()
              }
            }, idx * 380)
            this.replayTimers.push(timer)
          })
          if (events.length === 0) onEnd()
        })
        .catch((err) => onError(err instanceof Error ? err : new Error(String(err))))
      return
    }
    this.source = new EventSource(url)
    this.source.onmessage = (message) => onEvent(JSON.parse(message.data))
    this.source.addEventListener('end', () => {
      this.close()
      onEnd()
    })
    this.source.onerror = () => {
      if (this.source?.readyState === EventSource.CLOSED) {
        onError(new Error('The live event stream closed unexpectedly.'))
      }
    }
  }

  artifact(path?: string): string {
    if (!path) return ''
    if (path.startsWith('/saved/')) return savedUrl(path)
    if (path.startsWith('http://') || path.startsWith('https://')) {
      return path
    }
    return `/api/artifact?path=${encodeURIComponent(path)}`
  }

  bolLayoutPdf(document: string, sourcePdf: string | undefined, layout: BillOfLadingLayout): string {
    if (!sourcePdf) return ''
    if (this.staticMode || sourcePdf.startsWith('/saved/')) {
      return savedUrl(`/saved/layout-overlays/${docSlug(document)}__${docSlug(layout)}.pdf`)
    }
    return `/api/bill-of-lading/layout-pdf?path=${encodeURIComponent(sourcePdf)}&layout=${encodeURIComponent(layout)}`
  }

  close(): void {
    this.source?.close()
    this.source = undefined
    for (const t of this.replayTimers) {
      window.clearTimeout(t)
    }
    this.replayTimers = []
  }
}
