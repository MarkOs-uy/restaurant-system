import { useEffect, useRef, useState } from "react"

import { apiFetch } from "../api"
import { wsService } from "../services/wsService"
import { WSEvent } from "../types/webSocketEvents"
import type { WSEventParsed } from "../ws"

import { createRefreshQueue } from "../utils/refreshQueue"
import { printerChangedSinceEdit } from "../utils/printerEditConflict"
import { handleApiError } from "../utils/handleApiError"
import { showToast } from "../utils/showToast"

import "./PrintersPage.css"

import Page from "../components/Page"
import Card from "../components/Card"
import DataTable from "../components/DataTable"

import { PRINTER_ENCODINGS } from "../types/printer"

import type {
  PrinterResponse,
  PrinterTestResponse
} from "../types/printer"

import {
  emptyPrinterDraft,
  printerToDraft,
  buildPrinterChange
} from "../utils/printerConfiguration"

import type {
  PrinterDraft
} from "../utils/printerConfiguration"


type PrinterOperation = "save" | "status" | "test"


export default function PrintersPage() {

  const [printers, setPrinters] =
    useState<PrinterResponse[]>([])

  const [draft, setDraft] =
    useState(emptyPrinterDraft)

  const [editingPrinter, setEditingPrinter] =
    useState<PrinterResponse | null>(null)

  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [loadFailed, setLoadFailed] = useState(false)

  const [operation, setOperation] =
    useState<PrinterOperation | null>(null)

  const [notice, setNotice] = useState("")

  const [hasInteracted, setHasInteracted] = useState(false)

  const operationLock = useRef(false)
  const mutationInFlight = useRef(false)
  const mounted = useRef(false)

  const refresh = useRef<() => Promise<void>>(
    () => Promise.resolve()
  )


  // ---------------------------------------------------------
  // Sincronización de la lista de impresoras
  // ---------------------------------------------------------

  useEffect(() => {

    let active = true
    mounted.current = true

    const queue = createRefreshQueue(
      async () => {

        setRefreshing(true)

        try {

          const data = await apiFetch<PrinterResponse[]>(
            "/printers/",
            { suppressErrorToast: true }
          )

          if (!active) return

          setPrinters(
            [...data].sort((a, b) =>
              a.name.localeCompare(b.name)
            )
          )

          setLoadFailed(false)

        } finally {

          if (active) {
            setLoading(false)
            setRefreshing(false)
          }

        }
      },

      error => {

        if (!active) return

        console.error(
          "No se pudieron actualizar las impresoras",
          error
        )

        setLoadFailed(true)
      }
    )

    refresh.current = queue.request

    const recover = () => {
        if (mutationInFlight.current) return
        void queue.request()
    }

    const listener = ({ type }: WSEventParsed) => {

        if (type === WSEvent.PRINTER_UPDATED) {
            recover()
        }

    }

    wsService.subscribe(listener)
    wsService.connect()

    window.addEventListener("focus", recover)
    window.addEventListener("online", recover)

    const timer = window.setInterval(recover, 30000)

    recover()

    return () => {

      active = false
      mounted.current = false

      queue.dispose()
      wsService.unsubscribe(listener)

      window.removeEventListener("focus", recover)
      window.removeEventListener("online", recover)

      window.clearInterval(timer)

    }

  }, [])


  // ---------------------------------------------------------
  // Estado derivado y formulario
  // ---------------------------------------------------------

  const editingConflict = printerChangedSinceEdit(
    editingPrinter,
    printers
  )

  const change = buildPrinterChange(draft, editingPrinter)

  const disabled =
    loading || loadFailed || operation !== null

  const blocked = disabled || refreshing

  const canOperate = () =>
    !operationLock.current && !blocked


  function updateDraft<K extends keyof PrinterDraft>(
    key: K,
    value: PrinterDraft[K]
  ) {
    setHasInteracted(true)

    setDraft(current => ({
      ...current,
      [key]: value
    }))
  }


  const resetForm = () => {
    setEditingPrinter(null)
    setDraft(emptyPrinterDraft())
    setHasInteracted(false)
  }


  const editPrinter = (printer: PrinterResponse) => {

    if (!canOperate()) return

    setEditingPrinter(printer)
    setDraft(printerToDraft(printer))
    setNotice("")
    setHasInteracted(false)

  }


  const cancelEdit = () => {

    if (operationLock.current) return

    resetForm()
    setNotice("")

  }


  // ---------------------------------------------------------
  // Ejecución protegida de operaciones
  // ---------------------------------------------------------

  const runOperation = async (
    kind: PrinterOperation,
    action: () => Promise<void>
  ) => {

    if (!canOperate()) return

    operationLock.current = true
    mutationInFlight.current = true

    setOperation(kind)
    setNotice("")

    try {

      await action()

    } catch (error) {

      if (!mounted.current) return

      if (
        typeof error === "object" &&
        error !== null &&
        "status" in error &&
        typeof error.status === "number"
      ) {

        handleApiError(error)

        if (error.status >= 500) {
          setNotice(
            "No se pudo confirmar el resultado de la operación."
          )
        }

      } else {

        console.error(error)

        showToast(
          "No se pudo confirmar la operación."
        )

        setNotice(
          "Compruebe el resultado antes de repetir la operación."
        )

      }

      if (kind === "test") {

        setNotice(
          "Verifique la impresora físicamente antes de repetir la prueba."
        )

      }

    } finally {

        mutationInFlight.current = false

        try {

            if (mounted.current) {
            await refresh.current()
            }

        } finally {

            operationLock.current = false

            if (mounted.current) {
            setOperation(null)
            }

        }

    }

  }


  // ---------------------------------------------------------
  // Crear o actualizar impresora
  // ---------------------------------------------------------

  const savePrinter = async () => {

    if (!canOperate()) return

    if (editingConflict) {

      showToast(
        "La impresora cambió durante la edición. Revise su configuración."
      )

      return

    }

    const result = buildPrinterChange(
      draft,
      editingPrinter
    )

    if (result.kind === "error") {

      showToast(result.message)
      return

    }

    if (result.kind === "unchanged") {

      resetForm()
      setNotice("Sin cambios para guardar.")
      return

    }

    await runOperation("save", async () => {

      if (result.kind === "create") {

        await apiFetch<PrinterResponse>(
          "/printers/",
          {
            method: "POST",
            body: result.payload,
            suppressErrorToast: true
          }
        )

      } else {

        if (!editingPrinter) {
          throw new Error("No hay impresora en edición.")
        }

        await apiFetch<PrinterResponse>(
          `/printers/${editingPrinter.id}`,
          {
            method: "PATCH",
            body: result.payload,
            suppressErrorToast: true
          }
        )

      }

      if (mounted.current) {

        resetForm()

        setNotice(
          result.kind === "create"
            ? "Impresora creada."
            : "Impresora actualizada."
        )

      }

    })

  }


  // ---------------------------------------------------------
  // Activar / desactivar
  // ---------------------------------------------------------

  const setPrinterActive = async (
    printer: PrinterResponse
  ) => {

    if (!canOperate()) return

    if (editingPrinter?.id === printer.id) {

      showToast(
        "Guarde o cancele la edición antes de cambiar el estado."
      )

      return

    }

    if (printer.active && !window.confirm(
      `¿Desactivar ${printer.name}? ` +
      "Las estaciones asociadas conservarán su asignación, " +
      "pero dejarán de poder utilizar esta impresora mientras esté inactiva."
    )) {

      return

    }

    const action = printer.active
      ? "deactivate"
      : "activate"

    await runOperation("status", async () => {

      await apiFetch<PrinterResponse>(
        `/printers/${printer.id}/${action}`,
        {
          method: "PATCH",
          suppressErrorToast: true
        }
      )

      if (mounted.current) {

        setNotice(
          printer.active
            ? "Impresora desactivada."
            : "Impresora activada."
        )

      }

    })

  }


  // ---------------------------------------------------------
  // Impresión de diagnóstico
  // ---------------------------------------------------------

  const testPrinter = async (
    printer: PrinterResponse
  ) => {

    if (!canOperate() || !printer.active) return

    if (editingPrinter?.id === printer.id) {

      showToast(
        "Guarde o cancele los cambios antes de realizar la prueba."
      )

      return

    }

    if (!window.confirm(
      `¿Enviar un ticket de diagnóstico a ${printer.name}?`
    )) {

      return

    }

    await runOperation("test", async () => {

      const result = await apiFetch<PrinterTestResponse>(
        `/printers/${printer.id}/test`,
        {
          method: "POST",
          suppressErrorToast: true
        }
      )

      if (result?.status !== "sent") {

        throw new Error(
          "Respuesta de diagnóstico inesperada."
        )

      }

      if (mounted.current) {

        setNotice(
          `Diagnóstico enviado. Intentos: ${result.attempts}. ` +
          "Verifique físicamente el ticket."
        )

      }

    })

  }


  // ---------------------------------------------------------
  // Interfaz
  // ---------------------------------------------------------

  return (

    <Page title="Impresoras">

      <Card>

        <form 
          className="printer-form" 
          onSubmit={event => {
            event.preventDefault()
            void savePrinter()

          }}>

          <h2>
            {editingPrinter
              ? "Editar impresora"
              : "Nueva impresora"}
          </h2>

          <h3>Identificación y conexión</h3>

          <div className="printer-form__grid">

            <label>
              Nombre

              <input
                type="text"
                value={draft.name}
                maxLength={100}
                disabled={disabled}
                onChange={event =>
                  updateDraft("name", event.target.value)
                }
              />
            </label>

            <label>
              Dirección IPv4

              <input
                type="text"
                placeholder="192.168.1.100"
                value={draft.host}
                disabled={disabled}
                onChange={event =>
                  updateDraft("host", event.target.value)
                }
              />
            </label>

            <label>
              Puerto TCP

              <input
                type="number"
                min={1}
                max={65535}
                value={draft.port}
                disabled={disabled}
                onChange={event =>
                  updateDraft("port", event.target.value)
                }
              />
            </label>

          </div>

          <p className="printer-form__meta">
            Controlador: ESC/POS — Conexión TCP
          </p>

          <h3>Configuración del papel</h3>

          <div className="printer-form__grid">

            <label>
              Ancho del papel

              <select
                value={draft.paper_width_mm}
                disabled={disabled}
                onChange={event =>
                  updateDraft(
                    "paper_width_mm",
                    event.target.value
                  )
                }
              >
                {draft.paper_width_mm !== "58" &&
                 draft.paper_width_mm !== "80" && (
                  <option value={draft.paper_width_mm}>
                    Configuración no soportada
                  </option>
                )}

                <option value="58">58 mm</option>
                <option value="80">80 mm</option>
              </select>
            </label>

            <label>
              Caracteres por línea

              <input
                type="number"
                min={16}
                max={100}
                value={draft.chars_per_line}
                disabled={disabled}
                onChange={event =>
                  updateDraft(
                    "chars_per_line",
                    event.target.value
                  )
                }
              />
            </label>

            <label className="printer-form__check">
              <input
                type="checkbox"
                checked={draft.supports_cut}
                disabled={disabled}
                onChange={event =>
                  updateDraft(
                    "supports_cut",
                    event.target.checked
                  )
                }
              />

              Corte automático
            </label>

          </div>

          <h3>Configuración de caracteres</h3>

          <div className="printer-form__grid">

            <label>
              Codificación

              <select
                value={draft.encoding}
                disabled={disabled}
                onChange={event =>
                  updateDraft(
                    "encoding",
                    event.target.value
                  )
                }
              >

                {!PRINTER_ENCODINGS.some(
                  encoding => encoding === draft.encoding
                ) && (
                  <option value={draft.encoding}>
                    {draft.encoding} — No soportada
                  </option>
                )}

                {PRINTER_ENCODINGS.map(encoding => (

                  <option
                    key={encoding}
                    value={encoding}
                  >
                    {encoding}
                  </option>

                ))}

              </select>
            </label>

            <label>
              Página de códigos ESC/POS

              <input
                type="number"
                min={0}
                max={255}
                placeholder="Automática"
                value={draft.escpos_code_page}
                disabled={disabled}
                onChange={event =>
                  updateDraft(
                    "escpos_code_page",
                    event.target.value
                  )
                }
              />
            </label>

            <label className="printer-form__check">
              <input
                type="checkbox"
                checked={draft.disable_multibyte_mode}
                disabled={disabled}
                onChange={event =>
                  updateDraft(
                    "disable_multibyte_mode",
                    event.target.checked
                  )
                }
              />

              Deshabilitar modo multibyte

            </label>

          </div>

          {change.kind === "error" &&
            (hasInteracted || editingPrinter !== null) && (
            <p
                className="printer-form__validation"
                role="status"
            >
                {change.message}
            </p>
            )}

          {editingConflict && (

            <p role="alert">
              Otro cambio modificó esta impresora durante
              la edición. El borrador se conserva, pero
              no puede guardarse sobre esta versión.
              Cancele y vuelva a abrir la impresora.
            </p>

          )}

          <div className="printer-form__actions">

            <button
              type="submit"
              className="btn btn-primary"
              disabled={
                blocked ||
                editingConflict ||
                change.kind === "error"
              }
            >
              {operation === "save"
                ? "Guardando..."
                : editingPrinter
                  ? "Actualizar"
                  : "Crear"}
            </button>

            {editingPrinter && (

              <button
                type="button"
                className="btn btn-secondary"
                disabled={operation !== null}
                onClick={cancelEdit}
              >
                Cancelar
              </button>

            )}

            <button
              type="button"
              className="btn btn-secondary"
              disabled={
                loading ||
                refreshing ||
                operation !== null
              }
              onClick={() => {
                void refresh.current()
              }}
            >
              Actualizar lista
            </button>

          </div>

        </form>

      </Card>


      <Card>

        <h2>Impresoras registradas</h2>

        {loading && (
          <p role="status">Cargando impresoras...</p>
        )}

        {operation === "test" && (
          <p role="status">
            Enviando diagnóstico. Espere el resultado...
          </p>
        )}

        {notice && (
          <p role="status">{notice}</p>
        )}

        {loadFailed && (
          <p role="alert">
            No se pudo actualizar la lista.
            Pulse Actualizar lista antes de continuar.
          </p>
        )}

        <DataTable>

          <thead>

            <tr>
              <th>Nombre</th>
              <th>Conexión</th>
              <th>Papel</th>
              <th>Estado</th>
              <th className="admin-actions-column">
                Acciones
              </th>
            </tr>

          </thead>

          <tbody>

            {!loading &&
             !loadFailed &&
             printers.length === 0 && (

              <tr>
                <td
                  colSpan={5}
                  className="admin-table-empty"
                >
                  No hay impresoras registradas
                </td>
              </tr>

            )}

            {printers.map(printer => (

              <tr key={printer.id}>

                <td>
                  <strong>{printer.name}</strong>
                </td>

                <td>
                  {printer.host ?? "—"}:
                  {printer.port ?? "—"}
                </td>

                <td>
                  {printer.paper_width_mm} mm
                </td>

                <td>

                  <span className={
                    printer.active
                      ? "status-badge status-badge--active"
                      : "status-badge status-badge--inactive"
                  }>

                    {printer.active
                      ? "Activa"
                      : "Inactiva"}

                  </span>

                </td>

                <td>

                  <div className="admin-table-actions">

                    <button
                      type="button"
                      className="btn btn-secondary"
                      disabled={blocked}
                      onClick={() => editPrinter(printer)}
                    >
                      Editar
                    </button>

                    <button
                      type="button"
                      className={
                        printer.active
                          ? "btn btn-danger"
                          : "btn btn-success"
                      }
                      disabled={
                        blocked ||
                        editingPrinter?.id === printer.id
                      }
                      onClick={() => {
                        void setPrinterActive(printer)
                      }}
                    >
                      {printer.active
                        ? "Desactivar"
                        : "Activar"}
                    </button>

                    <button
                      type="button"
                      className="btn btn-secondary"
                      disabled={
                        blocked ||
                        !printer.active ||
                        editingPrinter?.id === printer.id
                      }
                      onClick={() => {
                        void testPrinter(printer)
                      }}
                    >
                      Imprimir prueba
                    </button>

                  </div>

                </td>

              </tr>

            ))}

          </tbody>

        </DataTable>

      </Card>

    </Page>

  )

}