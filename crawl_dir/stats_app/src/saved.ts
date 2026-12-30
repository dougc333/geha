/** The read-only website's answers. It has no server: `export_site.py` recorded what the server says. */
import { ApiError } from './http'
import type { Me } from './useAuth'

type Kind = 'runs' | 'harness' | 'guides' | 'approved' | 'pdfs'
type Sources = Record<Kind, Record<string, string>> & { recorded_at: string }

const ROOT = `${import.meta.env.BASE_URL}saved/`
const slug = (id: string) => id.replaceAll('/', '__')
const filePath = (path: string) => path.split('/').map(encodeURIComponent).join('/')
let sources: Sources | null = null

export const recordedAt = () => sources?.recorded_at ?? ''

async function read<T>(name: string): Promise<T> {
  const response = await fetch(`${ROOT}${filePath(name)}.json`)
  if (!response.ok) throw new ApiError(response.status, 'This part isn’t in the read-only copy.')
  return response.json() as Promise<T>
}

/** The page image or PDF behind an address the app uses, such as /api/pipeline/image?id=…&page=2. */
export function savedFile(address: string): string {
  const { pathname, searchParams, hash } = new URL(address, window.location.origin)
  const id = searchParams.get('id') ?? searchParams.get('sha256') ?? ''
  const kinds: Record<string, Kind> = {
    '/api/pipeline/image': 'runs', '/api/chunk-review/image': 'runs', '/api/harness/image': 'harness',
    '/api/guides/image': 'guides', '/api/approved/pdf': 'approved', '/api/plan-indexes/pdf': 'pdfs',
  }
  const source = sources?.[kinds[pathname]]?.[id]
  if (!source) return ''
  return pathname.endsWith('/pdf')
    ? `${ROOT}pdf/${filePath(source)}${hash}`
    : `${ROOT}page/${filePath(source.replace(/\.pdf$/, ''))}/${searchParams.get('page') ?? 1}.webp`
}

export async function savedAnswer(address: string, method: string): Promise<unknown> {
  if (method !== 'GET') throw new ApiError(405, 'This website is a read-only copy.')
  const { pathname, searchParams } = new URL(address, window.location.origin)
  const id = searchParams.get('id') ?? ''
  const page = searchParams.get('page') ?? '1'
  switch (pathname) {
    case '/api/me':
      sources = await read<Sources>('sources')
      return { username: 'visitor', role: 'viewer', must_change_password: false, permissions: ['approved.read', 'runs.read'] } satisfies Me
    case '/api/pipeline/queue': return { jobs: [], learned_from: 0 }
    case '/api/harness/docling': return { running: false, progress: '', summary: '', error: '' }
    // The buttons are shown greyed out, so the page looks like the app: see READ_ONLY in each tab.
    case '/api/pipeline/run': return { ...(await read<{ run: object }>(`run/${slug(id)}`)).run, cannot_approve: '' }
    case '/api/pipeline/page': return (await read<{ pages: Record<string, unknown> }>(`run/${slug(id)}`)).pages[page]
    case '/api/chunk-review/run': {
      const { documents } = await read<{ documents: { run: string | null; step: string }[] }>('pipeline')
      const approved = documents.some((document) => document.run === id && document.step === 'approved')
      return { ...(await read<object>(`chunks/${slug(id)}`)), can_review: true, document_approved: approved }
    }
    case '/api/harness/document': return (await read<{ document: unknown }>(`harness/${id}`)).document
    case '/api/harness/page': return (await read<{ pages: Record<string, unknown> }>(`harness/${id}`)).pages[page]
    case '/api/guides/document': return read(`guide/${id}`)
    case '/api/approved/document': return read(`approved/${slug(id)}`)
    case '/api/plan-indexes/search':
      return (await import('./savedSearch')).searchPlans(ROOT, await read('plan-indexes'), searchParams.get('q') ?? '', (searchParams.get('in') ?? '').split(','))
    case '/api/approved': {
      const query = (searchParams.get('q') ?? '').trim()
      const all = await read<{ id: string }[]>('approved')
      return query ? (await import('./savedSearch')).searchApproved(ROOT, all, query) : all
    }
    default: {
      const json = pathname.match(/^\/api\/raw-analysis\/json\/(\w+)$/)
      return read(json ? `raw/${json[1]}` : pathname.replace('/api/', ''))
    }
  }
}
