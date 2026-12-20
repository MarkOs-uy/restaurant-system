// Serializa refrescos y conserva una última invalidación mientras hay una
// consulta en curso. Todos los solicitantes esperan también ese refresco.
export function createRefreshQueue(
  load: () => Promise<void>,
  onError: (error: unknown) => void,
) {
  let current: Promise<void> | null = null
  let pending = false
  let disposed = false

  const request = (): Promise<void> => {
    if (disposed) return Promise.resolve()
    pending = true
    if (current) return current

    current = Promise.resolve().then(async () => {
      try {
        while (pending && !disposed) {
          pending = false
          try {
            await load()
          } catch (error) {
            if (!disposed) onError(error)
          }
        }
      } finally {
        current = null
      }
    })
    return current
  }

  return {
    request,
    dispose() {
      disposed = true
      pending = false
    }
  }
}
