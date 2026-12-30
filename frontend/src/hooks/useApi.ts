import { useCallback, useEffect, useRef, useState } from 'react'

export function useApi<T>(loader: () => Promise<T>, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const seq = useRef(0)

  const reload = useCallback(async () => {
    const id = ++seq.current
    setLoading(true)
    setError(null)
    try {
      const result = await loader()
      if (id === seq.current) setData(result)
    } catch (err) {
      if (id === seq.current) setError(err instanceof Error ? err.message : 'Failed to load data')
    } finally {
      if (id === seq.current) setLoading(false)
    }
    // Callers supply the dependencies for the request they construct.
    // eslint-disable-next-line react-hooks/exhaustive-deps, react-hooks/use-memo
  }, deps)

  useEffect(() => {
    const timer = window.setTimeout(() => void reload(), 0)
    return () => {
      window.clearTimeout(timer)
      seq.current += 1
    }
  }, [reload])

  return { data, loading, error, reload, setData }
}
