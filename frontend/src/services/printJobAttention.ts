import { apiFetch } from "../api"


export interface PrintJobAttentionSummary {

    blocked: number

    failed: number

    uncertain: number

    total: number
}


// -------------------------------------------------------
// Validar cantidades recibidas del backend.
// -------------------------------------------------------

function isValidCount(
    value: unknown
): value is number {

    return (

        typeof value === "number" &&

        Number.isSafeInteger(value) &&

        value >= 0
    )
}


function parseAttentionSummary(
    value: unknown
): PrintJobAttentionSummary {

    if (
        typeof value !== "object" ||
        value === null ||
        Array.isArray(value)
    ) {

        throw new Error(
            "Resumen de impresión inválido."
        )
    }

    const data = value as Record<string, unknown>

    const { blocked, failed, uncertain, total } = data

    if (

        !isValidCount(blocked) ||

        !isValidCount(failed) ||

        !isValidCount(uncertain) ||

        !isValidCount(total) ||

        total !== blocked + failed + uncertain

    ) {

        throw new Error(
            "Cantidades de incidencias inconsistentes."
        )
    }

    return {

        blocked,

        failed,

        uncertain,

        total,
    }
}


// -------------------------------------------------------
// Consultar incidencias administrativas.
// -------------------------------------------------------

export async function getPrintJobAttentionSummary(
    token: string,
    signal?: AbortSignal
): Promise<PrintJobAttentionSummary> {

    const response = await apiFetch<unknown>(
        "/print-jobs/attention-summary",
        {
            method: "GET",

            signal,

            cache: "no-store",

            suppressErrorToast: true,

            headers: {
                Authorization: `Bearer ${token}`,
            },
        }
    )

    return parseAttentionSummary(response)
}