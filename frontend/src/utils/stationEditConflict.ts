import type { Station } from "../types/station"

/** Detecta cambios remotos observados durante la edición.
 * No es control de concurrencia optimista en el servidor. */
export function stationChangedSinceEdit(
  original: Station | null,
  latest: readonly Station[],
): boolean {
  if (!original) return false
  const current = latest.find(station => station.id === original.id)
  return !current ||
    current.name !== original.name ||
    current.active !== original.active ||
    current.screen_enabled !== original.screen_enabled ||
    current.printer_enabled !== original.printer_enabled ||
    current.printer_id !== original.printer_id
}
