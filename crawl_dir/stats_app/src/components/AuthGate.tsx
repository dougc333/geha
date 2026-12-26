import { useCallback, useEffect, useMemo, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { ApiError, SIGNED_OUT, api, apiJson, errorText } from '../http'
import { card, errorBox, field, primary, secondary } from '../ui'
import { AuthContext } from '../useAuth'
import type { Me } from '../useAuth'

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="mx-auto grid max-w-sm gap-4 px-4 py-20 text-slate-900">
      <h1 className="text-2xl font-bold tracking-tight">{title}</h1>
      {children}
    </main>
  )
}

function SignIn({ onSignedIn, notice }: { onSignedIn: (me: Me) => void; notice: string | null }) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      onSignedIn(await apiJson<Me>('/api/login', { method: 'POST', body: { username, password } }))
    } catch (err) {
      setError(errorText(err))
      setPassword('')
      setBusy(false)
    }
  }

  return (
    <Panel title="Sign in to crawl_dir">
      <form onSubmit={(event) => void submit(event)} className={card}>
        <label className="grid gap-1 text-sm font-medium">
          Username
          <input className={field} autoComplete="username" autoFocus required value={username} onChange={(e) => setUsername(e.target.value)} />
        </label>
        <label className="grid gap-1 text-sm font-medium">
          Password
          <input className={field} type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        </label>
        {(error ?? notice) && <p role="alert" className={errorBox}>{error ?? notice}</p>}
        <button type="submit" className={primary} disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
      </form>
    </Panel>
  )
}

export function ChangePassword({ required, onDone, onCancel }: { required: boolean; onDone: () => void; onCancel: () => void }) {
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [repeat, setRepeat] = useState('')
  const [error, setError] = useState<string | null>(null)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (next !== repeat) return setError('The two new passwords differ.')
    try {
      await api('/api/password', { method: 'POST', body: { current, new: next } })
      onDone()
    } catch (err) {
      setError(errorText(err))
    }
  }

  return (
    <Panel title="Choose a new password">
      <form onSubmit={(event) => void submit(event)} className={card}>
        <p className="text-sm text-slate-600">
          {required && 'Your current password is temporary. '}Use 8 characters or more. You'll sign in again afterwards.
        </p>
        {([['Current password', current, setCurrent, 'current-password'], ['New password', next, setNext, 'new-password'], ['Repeat new password', repeat, setRepeat, 'new-password']] as const).map(
          ([label, value, set, complete]) => (
            <label key={label} className="grid gap-1 text-sm font-medium">
              {label}
              <input className={field} type="password" autoComplete={complete} required value={value} onChange={(e) => set(e.target.value)} />
            </label>
          ),
        )}
        {error && <p role="alert" className={errorBox}>{error}</p>}
        <button type="submit" className={primary}>Change password</button>
        <button type="button" className={secondary} onClick={onCancel}>{required ? 'Sign out' : 'Cancel'}</button>
      </form>
    </Panel>
  )
}

/** Shows the app only to a signed-in user. */
export function AuthGate({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null)
  const [checked, setChecked] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)

  useEffect(() => {
    apiJson<Me>('/api/me')
      .then(setMe)
      .catch((err) => {
        if (!(err instanceof ApiError && err.status === 401)) setNotice(`Can't reach the server: ${errorText(err)}`)
      })
      .finally(() => setChecked(true))
    const signedOut = () => setMe(null)
    window.addEventListener(SIGNED_OUT, signedOut)
    return () => window.removeEventListener(SIGNED_OUT, signedOut)
  }, [])

  const signOut = useCallback(async () => {
    await api('/api/logout', { method: 'POST' }).catch(() => undefined)
    setMe(null)
  }, [])

  const value = useMemo(
    () => me && { me, signOut, can: (permission: string) => me.permissions.includes(permission) },
    [me, signOut],
  )
  if (!checked) return null
  if (!value) return <SignIn notice={notice} onSignedIn={(user) => { setNotice(null); setMe(user) }} />
  if (value.me.must_change_password)
    return <ChangePassword required onDone={() => setMe(null)} onCancel={() => void signOut()} />
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
