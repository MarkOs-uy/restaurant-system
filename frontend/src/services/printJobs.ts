import { apiFetch } from "../api"

import type {
  PrintJobResponse,
  PrintJobFilters,
  PrintJobPage,
  PrintJobDetailResponse
} from "../types/printJob"


export const PRINT_JOB_PAGE_SIZE = 50


export async function listPrintJobs(
  filters: PrintJobFilters,
  page: number = 0,
  signal?: AbortSignal
): Promise<PrintJobPage> {

  const offset = page * PRINT_JOB_PAGE_SIZE

  if (
    !Number.isSafeInteger(page) ||
    page < 0 ||
    !Number.isSafeInteger(offset)
  ) {
    throw new Error("Página inválida.")
  }

  const params = new URLSearchParams()

  params.set(
    "limit",
    String(PRINT_JOB_PAGE_SIZE + 1)
  )

  params.set("offset", String(offset))

  if (filters.status !== undefined) {
    params.set("status", filters.status)
  }

  const idFields = [
    "printer_id",
    "station_id",
    "order_id"
  ] as const

  for (const field of idFields) {

    const value = filters[field]

    if (value === undefined) continue

    if (
      !Number.isSafeInteger(value) ||
      value <= 0
    ) {
      throw new Error(`Identificador inválido: ${field}`)
    }

    params.set(field, String(value))

  }

  const rows = await apiFetch<PrintJobResponse[]>(
    `/print-jobs/?${params.toString()}`,
    {
      suppressErrorToast: true,
      ...(signal ? { signal } : {})
    }
  )

  return {
    jobs: rows.slice(0, PRINT_JOB_PAGE_SIZE),
    hasNext: rows.length > PRINT_JOB_PAGE_SIZE
  }

}

// -------------------------------------------------------
// Obtener el detalle histórico de un trabajo de impresión.
// -------------------------------------------------------

export async function getPrintJobDetail(
    jobId: number,
    signal?: AbortSignal
): Promise<PrintJobDetailResponse> {

    if (
        !Number.isSafeInteger(jobId) ||
        jobId <= 0
    ) {
        throw new Error("Identificador de trabajo inválido.")
    }

    return apiFetch<PrintJobDetailResponse>(
        `/print-jobs/${jobId}`,
        {
            suppressErrorToast: true,
            ...(signal ? { signal } : {}),
        }
    )
}