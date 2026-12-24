import type { PrinterResponse } from "../types/printer"

/**
 * Detecta cambios remotos observados durante la edición.
 * No sustituye el control de concurrencia del servidor.
 */
export function printerChangedSinceEdit(
  original: PrinterResponse | null,
  latest: readonly PrinterResponse[]
): boolean {

  if (!original) return false

  const current = latest.find(
    printer => printer.id === original.id
  )

  return !current ||
    current.name !== original.name ||
    current.active !== original.active ||
    current.driver_type !== original.driver_type ||
    current.connection_type !== original.connection_type ||
    current.host !== original.host ||
    current.port !== original.port ||
    current.paper_width_mm !== original.paper_width_mm ||
    current.chars_per_line !== original.chars_per_line ||
    current.encoding !== original.encoding ||
    current.escpos_code_page !== original.escpos_code_page ||
    current.disable_multibyte_mode !== original.disable_multibyte_mode ||
    current.supports_cut !== original.supports_cut
}