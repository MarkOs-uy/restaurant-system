/**
 * Subconjunto de PrinterResponse requerido por el selector de estaciones.
 * La API devuelve además los datos de conexión y configuración de impresión.
 */

export interface PrinterSummary {
  id: number
  name: string
  active: boolean
}

export type PrinterDriverType = "ESCPOS"

export type PrinterConnectionType = "TCP"

export type PrinterPaperWidth = 58 | 80

export const PRINTER_ENCODINGS = [
  "cp437",
  "cp850",
  "cp858",
  "cp1252"
] as const

export type PrinterEncoding =
  typeof PRINTER_ENCODINGS[number]


export interface PrinterResponse extends PrinterSummary {
  restaurant_id: number

  driver_type: PrinterDriverType
  connection_type: PrinterConnectionType

  host: string | null
  port: number | null

  paper_width_mm: number
  chars_per_line: number

  encoding: string
  escpos_code_page: number | null
  disable_multibyte_mode: boolean

  supports_cut: boolean

  created_at: string
}


export interface PrinterConfiguration {
  name: string

  driver_type: PrinterDriverType
  connection_type: PrinterConnectionType

  host: string
  port: number

  paper_width_mm: PrinterPaperWidth
  chars_per_line: number

  encoding: PrinterEncoding
  escpos_code_page: number | null
  disable_multibyte_mode: boolean

  supports_cut: boolean
}


export interface PrinterCreate extends PrinterConfiguration {
  active: boolean
}


export type PrinterUpdate = Partial<PrinterConfiguration>


export interface PrinterTestResponse {
  printer_id: number
  status: "sent"
  message: string
  attempts: number
  physical_print_confirmed: boolean
}
