import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { api, apiJson, errorText } from '../http'
import { card, errorBox, field, okBox, primary, secondary } from '../ui'
import type { Role } from '../useAuth'

const ROLES: { id: Role; text: string }[] = [
  { id: 'viewer', text: 'Viewer: reads approved documents labeled public or internal' },
  { id: 'operator', text: 'Operator: also starts pipeline runs and scans, and builds the index' },
  { id: 'reviewer', text: 'Reviewer: sees all documents and approves pages and runs' },
  { id: 'admin', text: 'Admin: everything, including users, labels and original text' },
]

type User = { username: string; role: Role; active: number; must_change_password: number }

export function UsersTab() {
  const [users, setUsers] = useState<User[]>([])
  const [form, setForm] = useState({ username: '', password: '', role: 'viewer' as Role })
  const [error, setError] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const load = useCallback(async () => setUsers(await apiJson<User[]>('/api/users')), [])
  useEffect(() => void load().catch((err) => setError(errorText(err))), [load])

  const send = async (path: string, method: string, body: unknown, done: string) => {
    setError(null)
    setMessage(null)
    try {
      await api(path, { method, body })
      setMessage(done)
      await load()
      return true
    } catch (err) {
      setError(errorText(err))
      return false
    }
  }
  const change = (user: User, body: unknown, done: string) =>
    send(`/api/users/${encodeURIComponent(user.username)}`, 'PATCH', body, done)
  const add = async (event: FormEvent) => {
    event.preventDefault()
    if (await send('/api/users', 'POST', form, `Added ${form.username}. They'll choose their own password when they first sign in.`))
      setForm({ username: '', password: '', role: 'viewer' })
  }

  return (
    <section className={card}>
      <form onSubmit={(event) => void add(event)} className="flex flex-wrap items-end gap-2">
        <label className="grid gap-1 text-xs font-medium">Username<input className={field} required autoComplete="off" value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} /></label>
        <label className="grid gap-1 text-xs font-medium">Temporary password<input className={field} type="password" required minLength={8} autoComplete="new-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></label>
        <label className="grid gap-1 text-xs font-medium">Role
          <select className={field} value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as Role })}>
            {ROLES.map((role) => <option key={role.id} value={role.id}>{role.id}</option>)}
          </select>
        </label>
        <button type="submit" className={primary}>Add user</button>
      </form>
      <ul className="grid gap-0.5 text-xs text-slate-600">{ROLES.map((role) => <li key={role.id}>{role.text}</li>)}</ul>
      {error && <p role="alert" className={errorBox}>{error}</p>}
      {message && <p role="status" className={okBox}>{message}</p>}
      <table className="w-full text-left text-sm">
        <thead className="border-b border-slate-200 text-xs text-slate-500"><tr><th className="py-2">User</th><th>Role</th><th>Status</th><th /></tr></thead>
        <tbody>
          {users.map((user) => (
            <tr key={user.username} className="border-b border-slate-100">
              <td className="py-2 pr-3 break-all">{user.username}</td>
              <td className="py-2 pr-3">
                <select aria-label={`Role of ${user.username}`} className={field} value={user.role} onChange={(e) => void change(user, { role: e.target.value }, `${user.username} is now ${e.target.value}. They'll need to sign in again.`)}>
                  {ROLES.map((role) => <option key={role.id} value={role.id}>{role.id}</option>)}
                </select>
              </td>
              <td className="py-2 pr-3">{!user.active ? 'Off' : user.must_change_password ? 'Temporary password' : 'Active'}</td>
              <td className="py-2 text-right">
                <button type="button" className={secondary} onClick={() => void change(user, { active: !user.active }, `${user.username} turned ${user.active ? 'off' : 'on'}.`)}>
                  Turn {user.active ? 'off' : 'on'}
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}

type Entry = { id: number; at: string; username: string; action: string; target: string; detail: Record<string, unknown> }

export function AuditTab() {
  const [entries, setEntries] = useState<Entry[]>([])
  const [error, setError] = useState<string | null>(null)
  useEffect(() => void apiJson<Entry[]>('/api/audit').then(setEntries).catch((err) => setError(errorText(err))), [])
  return (
    <section className={card}>
      <p className="text-sm text-slate-600">The latest 500 sign-ins, approvals, label and account changes, and views of original text.</p>
      {error && <p role="alert" className={errorBox}>{error}</p>}
      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead className="border-b border-slate-200 text-slate-500"><tr><th className="py-2">When</th><th>Who</th><th>Action</th><th>On</th><th>Detail</th></tr></thead>
          <tbody>
            {entries.map((entry) => (
              <tr key={entry.id} className="border-b border-slate-100 align-top">
                <td className="py-1.5 pr-3 whitespace-nowrap">{new Date(entry.at).toLocaleString()}</td>
                <td className="py-1.5 pr-3">{entry.username}</td>
                <td className="py-1.5 pr-3 whitespace-nowrap">{entry.action}</td>
                <td className="py-1.5 pr-3 break-all">{entry.target}</td>
                <td className="py-1.5 break-all text-slate-600">{Object.entries(entry.detail).map(([key, value]) => `${key}: ${value ?? 'none'}`).join(', ')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
