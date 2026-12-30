import { savedAnswer, savedFile } from './saved'

/** True on the public website: a read-only copy that answers from saved files instead of a server. */
export const READ_ONLY = import.meta.env.MODE === 'site'

/** One place for API calls: adds the header the server requires and reports a lost session. */
export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export const SIGNED_OUT = 'crawl:signed-out'

export async function api(path: string, options: { method?: string; body?: unknown } = {}): Promise<Response> {
  if (READ_ONLY) return Response.json(await savedAnswer(path, options.method ?? 'GET'))
  const response = await fetch(path, {
    method: options.method ?? 'GET',
    headers: {
      'X-Crawl-App': '1',
      ...(options.body === undefined ? {} : { 'Content-Type': 'application/json' }),
    },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  })
  if (response.ok) return response
  if (response.status === 401 && path !== '/api/login') window.dispatchEvent(new Event(SIGNED_OUT))
  const text = await response.text()
  // The server's own text for a route it doesn't have. The page is newer than the running server.
  if (text === '404: Not Found') throw new ApiError(404, 'The server is running older code than this page. Restart stats_server, then refresh.')
  throw new ApiError(response.status, text || `Request failed (${response.status})`)
}

export async function apiJson<T>(path: string, options?: { method?: string; body?: unknown }): Promise<T> {
  return (await api(path, options)).json() as Promise<T>
}

/** The address of an image or PDF the server sends. */
export const fileUrl = (path: string) => (READ_ONLY ? savedFile(path) : path)

export const errorText = (error: unknown) => (error instanceof Error ? error.message : String(error))
