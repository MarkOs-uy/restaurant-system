import type { ProductionMode } from "../types/productionMode"
import type { Station, StationCreate, StationUpdate } from "../types/station"
import type { PrinterSummary } from "../types/printer"

export interface StationDraft {
  name: string
  mode: ProductionMode
  printerId: number | null
}

export function stationMode(station: Pick<Station, "screen_enabled" | "printer_enabled">): ProductionMode | null {
  if (station.screen_enabled) return station.printer_enabled ? "HYBRID" : "DIGITAL"
  return station.printer_enabled ? "TRADITIONAL" : null
}

export function stationModeName(mode: ProductionMode | null): string {
  switch (mode) {
    case "DIGITAL": return "Digital"
    case "TRADITIONAL": return "Tradicional"
    case "HYBRID": return "Híbrida"
    default: return "Configuración inválida"
  }
}

export function emptyStationDraft(): StationDraft {
  return { name: "", mode: "DIGITAL", printerId: null }
}

export type StationChange =
  | { kind: "error"; message: string }
  | { kind: "unchanged" }
  | { kind: "create"; payload: StationCreate }
  | { kind: "update"; payload: StationUpdate }

export function buildStationChange(
  draft: StationDraft,
  original: Station | null,
  printers: readonly PrinterSummary[],
): StationChange {
  const name = draft.name.trim()
  if (!name) return { kind: "error", message: "Ingrese un nombre de estación." }

  if (draft.mode !== "DIGITAL" && draft.mode !== "TRADITIONAL" && draft.mode !== "HYBRID") {
    return { kind: "error", message: "Seleccione una modalidad válida." }
  }

  const screen_enabled = draft.mode !== "TRADITIONAL"
  const printer_enabled = draft.mode !== "DIGITAL"

  // Una edición de nombre no altera una asignación previa, aunque el
  // dispositivo esté inactivo o la impresión se encuentre deshabilitada.
  const configurationUnchanged = original !== null &&
    original.screen_enabled === screen_enabled &&
    original.printer_enabled === printer_enabled &&
    (!printer_enabled || original.printer_id === draft.printerId)

  if (configurationUnchanged) {
    return name === original.name
      ? { kind: "unchanged" }
      : { kind: "update", payload: { name } }
  }

  // Al cambiar a digital se deshabilita y desasigna la impresora en el mismo PATCH.
  const printer_id = printer_enabled ? draft.printerId : null

  if (printer_enabled) {
    if (printer_id === null || !Number.isSafeInteger(printer_id) || printer_id <= 0) {
      return { kind: "error", message: "Seleccione una impresora activa." }
    }
    const printer = printers.find(p => p.id === printer_id)
    if (!printer?.active) {
      return { kind: "error", message: "La impresora seleccionada no está activa. Seleccione otra." }
    }
  }

  // Los canales y la impresora se guardan juntos, nunca mediante varios PATCH.
  const configuration = { screen_enabled, printer_enabled, printer_id }
  if (!original) return { kind: "create", payload: { name, ...configuration } }
  return {
    kind: "update",
    payload: { ...(name !== original.name ? { name } : {}), ...configuration }
  }
}
