import { apiFetch } from "../api"

import type {
    PrintJobActionResponse,
    PrintJobActionPage,
} from "../types/printJobAction"


export const PRINT_JOB_ACTION_PAGE_SIZE = 20


export async function listPrintJobActions(
    jobId: number,
    page = 0,
    signal?: AbortSignal
): Promise<PrintJobActionPage> {

    if (
        !Number.isSafeInteger(jobId) ||
        jobId <= 0
    ) {
        throw new Error("Identificador de trabajo inválido.")
    }

    const offset = page * PRINT_JOB_ACTION_PAGE_SIZE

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
        String(PRINT_JOB_ACTION_PAGE_SIZE + 1)
    )

    params.set("offset", String(offset))

    const actions = await apiFetch<PrintJobActionResponse[]>(
        `/print-jobs/${jobId}/actions?${params.toString()}`,
        {
            suppressErrorToast: true,
            ...(signal ? { signal } : {}),
        }
    )

    return {

        actions: actions.slice(
            0,
            PRINT_JOB_ACTION_PAGE_SIZE
        ),

        hasNext:
            actions.length > PRINT_JOB_ACTION_PAGE_SIZE,
    }
}