import createClient from 'openapi-fetch'
import type { paths, components } from '@/api/schema'
import { apiBase } from '@/lib/config'
import { session } from './session'

export type Schemas = components['schemas']
export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details?: unknown) { super(message) }
}

const isAuthUrl = (u: string) => /\/admin\/v1\/auth\/(sign-in|step-up)/.test(u)

/** A 401 that means "that authenticator code was wrong" (ending a session, deleting a business, approving a deletion) is not the end of the session. */
const WRONG_CODE = new Set(['invalid_code'])

/** Attaches the console session. A 401 anywhere except the sign-in itself means the session is over (unless it only says a code was wrong):
 *  forget it, and the app shows the sign-in. */
async function adminFetch(input: Request): Promise<Response> {
  const s = session.get()
  const req = input.clone()
  if (s) req.headers.set('Authorization', `Bearer ${s.access}`)
  const res = await fetch(req)
  if (res.status === 401 && !isAuthUrl(input.url)) {
    const code = await res.clone().json().then((b: { error?: { code?: string } }) => b?.error?.code).catch(() => undefined)
    if (!code || !WRONG_CODE.has(code)) session.clear()
  }
  return res
}

/** Calls the console API by path, for the routes added with two admins and protected deletion (ADR 0085, 0086) until the generated schema
 *  (frontend/src/api/schema.d.ts, from backend/openapi.json) is regenerated. Same session, same error format, same 401 rule as `api`. */
export async function call<T>(method: 'GET' | 'POST', path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const res = await adminFetch(new Request(`${apiBase()}${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), credentials: 'same-origin' }))
  const data = res.status === 204 ? undefined : await res.json().catch(() => undefined)
  if (!res.ok) {
    const e = (data as { error?: { code?: string; message?: string; details?: unknown } } | undefined)?.error
    throw new ApiError(res.status, e?.code ?? 'error', e?.message ?? `Request failed (${res.status})`, e?.details)
  }
  return data as T
}

/** Who is signed in (ADR 0085). */
export interface Me { username: string; admin: number; phone: string; email: string; role: string; other_admin: string | null; expires_at: string }

export let api: ReturnType<typeof createClient<paths>>
export function initApi() { api = createClient<paths>({ baseUrl: apiBase(), fetch: adminFetch as never }) }

/** Unwrap an openapi-fetch result: return the data or throw a typed ApiError (the server's consistent error format). */
export async function ok<T>(p: Promise<{ data?: T; error?: unknown; response: Response }>): Promise<T> {
  const r = await p
  if (r.error !== undefined || !r.response.ok) {
    const e = (r.error as { error?: { code?: string; message?: string; details?: unknown } } | undefined)?.error
    throw new ApiError(r.response.status, e?.code ?? 'error', e?.message ?? `Request failed (${r.response.status})`, e?.details)
  }
  return r.data as T
}
