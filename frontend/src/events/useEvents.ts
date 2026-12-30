import { createContext, useContext } from 'react'
type EventsValue = {
  revision: number
  lastEvent: string | null
  bump: () => void
}

export const EventsContext = createContext<EventsValue>({ revision: 0, lastEvent: null, bump: () => {} })

export function useEvents(): EventsValue {
  return useContext(EventsContext)
}
