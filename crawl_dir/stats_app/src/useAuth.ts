import { createContext, useContext } from 'react'

export type Role = 'viewer' | 'reviewer' | 'operator' | 'admin'

export type Me = {
  username: string
  role: Role
  must_change_password: boolean
  permissions: string[]
}

export type Auth = { me: Me; can: (permission: string) => boolean; signOut: () => Promise<void> }

export const AuthContext = createContext<Auth | null>(null)

/** The signed-in user. `can` only decides what to show; the server checks every request. */
export function useAuth(): Auth {
  const auth = useContext(AuthContext)
  if (!auth) throw new Error('useAuth must be used inside <AuthGate>')
  return auth
}
