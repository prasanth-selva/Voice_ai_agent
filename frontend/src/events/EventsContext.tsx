import { useCallback, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'

import { useAuth } from '../auth/useAuth'

import { EventsContext } from './useEvents'
export function EventsProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth()
  const [revision, setRevision] = useState(0)
  const [lastEvent, setLastEvent] = useState<string | null>(null)
  const bump = useCallback(() => setRevision((r) => r + 1), [])

  useEffect(() => {
    if (!user) return
    if (typeof EventSource === 'undefined') return
    const source = new EventSource('/api/events/stream')
    const onUpdate = (event: Event) => {
      setLastEvent(event.type)
      bump()
    }
    source.addEventListener('notification', onUpdate)
    source.addEventListener('appointments', onUpdate)
    return () => source.close()
  }, [user, bump])

  const value = useMemo(() => ({ revision, lastEvent, bump }), [revision, lastEvent, bump])
  return <EventsContext.Provider value={value}>{children}</EventsContext.Provider>
}
