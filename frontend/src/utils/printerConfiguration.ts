import { PRINTER_ENCODINGS } from "../types/printer"

import type {
  PrinterResponse,
  PrinterConfiguration,
  PrinterCreate,
  PrinterUpdate,
  PrinterEncoding
} from "../types/printer"


export interface PrinterDraft {
  name: string
  host: string
  port: string

  paper_width_mm: string
  chars_per_line: string

  encoding: string
  escpos_code_page: string
  disable_multibyte_mode: boolean

  supports_cut: boolean
}


export function emptyPrinterDraft(): PrinterDraft {
  return {
    name: "",
    host: "",
    port: "9100",

    paper_width_mm: "80",
    chars_per_line: "42",

    encoding: "cp850",
    escpos_code_page: "",
    disable_multibyte_mode: false,

    supports_cut: true
  }
}


export function printerToDraft(
  printer: PrinterResponse
): PrinterDraft {

  return {
    name: printer.name,
    host: printer.host ?? "",
    port: String(printer.port ?? ""),

    paper_width_mm: String(printer.paper_width_mm),
    chars_per_line: String(printer.chars_per_line),

    encoding: printer.encoding,
    escpos_code_page: String(
      printer.escpos_code_page ?? ""
    ),

    disable_multibyte_mode:
      printer.disable_multibyte_mode,

    supports_cut: printer.supports_cut
  }
}


function isValidIPv4(value: string): boolean {
  const parts = value.split(".")

  return parts.length === 4 &&
    parts.every(part =>
      /^(0|[1-9]\d{0,2})$/.test(part) &&
      Number(part) <= 255
    )
}


function parseInteger(
  value: string,
  min: number,
  max: number
): number | null {

  if (!/^\d+$/.test(value)) return null

  const number = Number(value)

  return Number.isSafeInteger(number) &&
    number >= min &&
    number <= max
      ? number
      : null
}


function isPrinterEncoding(
  value: string
): value is PrinterEncoding {

  return PRINTER_ENCODINGS.some(
    encoding => encoding === value
  )
}


export type PrinterChange =
  | { kind: "error"; message: string }
  | { kind: "unchanged" }
  | { kind: "create"; payload: PrinterCreate }
  | { kind: "update"; payload: PrinterUpdate }


export function buildPrinterChange(
  draft: PrinterDraft,
  original: PrinterResponse | null
): PrinterChange {

  const name = draft.name.trim()
  const host = draft.host.trim()

  if (!name || [...name].length > 100) {
    return {
      kind: "error",
      message: "El nombre debe contener entre 1 y 100 caracteres."
    }
  }

  if (!isValidIPv4(host)) {
    return {
      kind: "error",
      message: "Ingrese una dirección IPv4 válida."
    }
  }

  const port = parseInteger(draft.port, 1, 65535)

  if (port === null) {
    return {
      kind: "error",
      message: "El puerto debe estar entre 1 y 65535."
    }
  }

  const width = parseInteger(
    draft.paper_width_mm, 58, 80
  )

  if (width !== 58 && width !== 80) {
    return {
      kind: "error",
      message: "Seleccione un ancho de papel válido."
    }
  }

  const charsPerLine = parseInteger(
    draft.chars_per_line, 16, 100
  )

  if (charsPerLine === null) {
    return {
      kind: "error",
      message: "Los caracteres por línea deben estar entre 16 y 100."
    }
  }

  if (!isPrinterEncoding(draft.encoding)) {
    return {
      kind: "error",
      message: "Seleccione una codificación válida."
    }
  }

  const codePage = draft.escpos_code_page === ""
    ? null
    : parseInteger(draft.escpos_code_page, 0, 255)

  if (draft.escpos_code_page !== "" && codePage === null) {
    return {
      kind: "error",
      message: "La página de códigos debe estar entre 0 y 255."
    }
  }

  const configuration: PrinterConfiguration = {
    name,

    driver_type: "ESCPOS",
    connection_type: "TCP",

    host,
    port,

    paper_width_mm: width,
    chars_per_line: charsPerLine,

    encoding: draft.encoding,
    escpos_code_page: codePage,

    disable_multibyte_mode:
      draft.disable_multibyte_mode,

    supports_cut: draft.supports_cut
  }

  if (!original) {
    return {
      kind: "create",
      payload: {
        ...configuration,
        active: true
      }
    }
  }

  const payload: PrinterUpdate = {}

  if (configuration.name !== original.name)
    payload.name = configuration.name

  if (configuration.host !== original.host)
    payload.host = configuration.host

  if (configuration.port !== original.port)
    payload.port = configuration.port

  if (configuration.paper_width_mm !== original.paper_width_mm)
    payload.paper_width_mm = configuration.paper_width_mm

  if (configuration.chars_per_line !== original.chars_per_line)
    payload.chars_per_line = configuration.chars_per_line

  if (configuration.encoding !== original.encoding)
    payload.encoding = configuration.encoding

  if (configuration.escpos_code_page !== original.escpos_code_page)
    payload.escpos_code_page = configuration.escpos_code_page

  if (configuration.disable_multibyte_mode !== original.disable_multibyte_mode)
    payload.disable_multibyte_mode = configuration.disable_multibyte_mode

  if (configuration.supports_cut !== original.supports_cut)
    payload.supports_cut = configuration.supports_cut

  if (Object.keys(payload).length === 0) {
    return { kind: "unchanged" }
  }

  return {
    kind: "update",
    payload
  }
}