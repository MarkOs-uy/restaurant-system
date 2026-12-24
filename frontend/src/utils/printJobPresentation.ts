import {
  PrintJobStatus,
  KitchenTicketType,
} from "../types/printJob"

import { PrintJobActionType } from "../types/printJobAction"

export const PRINT_JOB_STATUS_LABELS: Record<
  PrintJobStatus,
  string
> = {

  PENDING: "Pendiente",
  PROCESSING: "Procesando",
  RETRY_WAIT: "Esperando reintento",
  SENT: "Enviado",
  FAILED: "Fallido",
  UNCERTAIN: "Entrega incierta",
  BLOCKED: "Bloqueado",
  DISCARDED: "Descartado",
  CONFIRMED: "Entrega confirmada"

}


export const PRINT_JOB_STATUS_DESCRIPTIONS: Record<
  PrintJobStatus,
  string
> = {

  PENDING:
    "Trabajo pendiente de procesamiento.",

  PROCESSING:
    "El trabajador está procesando el trabajo.",

  RETRY_WAIT:
    "Existe un reintento programado.",

  SENT:
    "Datos enviados. La impresión física no está confirmada.",

  FAILED:
    "El trabajo no se completó. Requiere revisión.",

  UNCERTAIN:
    "No es posible determinar si la comanda fue impresa.",

  BLOCKED:
    "El trabajo presenta un bloqueo que requiere revisión.",

  DISCARDED:
    "Trabajo descartado administrativamente.",

  CONFIRMED:
    "Entrega confirmada manualmente."

}


export const KITCHEN_TICKET_TYPE_LABELS: Record<
  KitchenTicketType,
  string
> = {

  NEW_ORDER: "Nueva comanda",
  ADDITION: "Adición",
  CANCELLATION: "Contracomanda"

}

export const PRINT_JOB_ACTION_LABELS: Record<
    PrintJobActionType,
    string
> = {

    DISCARD: "Trabajo descartado",

    RETRY_NOW: "Reintento inmediato solicitado",

    UNBLOCK: "Trabajo desbloqueado",

    RETRY_FAILED: "Nuevo ciclo de intentos autorizado",

    CONFIRM_DELIVERY: "Entrega confirmada manualmente",

    RETRY_UNCERTAIN: "Reenvío incierto autorizado",

    REPRINT: "Reimpresión registrada",
}