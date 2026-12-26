import { useCallback, useSyncExternalStore } from 'react'

const subscribe = (changed: () => void) => {
  window.addEventListener('hashchange', changed)
  return () => window.removeEventListener('hashchange', changed)
}

function decode(text: string): string {
  try {
    return decodeURIComponent(text)
  } catch {
    return ''
  }
}

/** The open tab and document, kept in the address (#approved/some-id) so the browser's Back button works. */
export function useRoute(): { tab: string; item: string | null; go: (tab: string, item?: string | null) => void } {
  const hash = useSyncExternalStore(subscribe, () => window.location.hash)
  const [tab, item] = hash.slice(1).split('/', 2)
  const go = useCallback((nextTab: string, nextItem?: string | null) => {
    window.location.hash = nextItem ? `${nextTab}/${encodeURIComponent(nextItem)}` : nextTab
  }, [])
  return { tab: decode(tab), item: item ? decode(item) : null, go }
}
