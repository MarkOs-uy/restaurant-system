import { useEffect, useRef, useState } from "react"

import { apiFetch } from "../api"
import { wsService } from "../services/wsService"
import { WSEvent } from "../types/webSocketEvents"
import type { WSEventParsed } from "../ws"
import { createRefreshQueue } from "../utils/refreshQueue"
import { stationChangedSinceEdit } from "../utils/stationEditConflict"
import Page from "../components/Page"
import Card from "../components/Card"
import DataTable from "../components/DataTable"
import { showToast } from "../utils/showToast"
import { handleApiError } from "../utils/handleApiError"

import type { ApiError } from "../types/apiError"
import type { Station } from "../types/station"
import type { PrinterSummary } from "../types/printer"
import type { ProductionMode } from "../types/productionMode"

import {
  buildStationChange,
  emptyStationDraft,
  stationMode,
  stationModeName,
} from "../utils/stationConfiguration"

function reportMutationError(error: unknown) {
  if (typeof error === "object" && error !== null &&
      "status" in error && typeof error.status === "number") {
    handleApiError(error as ApiError)
  } else {
    showToast("No se pudo confirmar la operación. Compruebe la lista actualizada antes de repetir.")
  }
}

export default function StationsPage() {
  const [stations, setStations] = useState<Station[]>([])
  const [printers, setPrinters] = useState<PrinterSummary[]>([])
  const [draft, setDraft] = useState(emptyStationDraft)
  const [editingStation, setEditingStation] = useState<Station | null>(null)

  const [loading, setLoading] = useState(true)
  const [loadFailed, setLoadFailed] = useState(false)
  const [saving, setSaving] = useState(false)
  const [notice, setNotice] = useState("")
  const operationLock = useRef(false)
  const mounted = useRef(false)
  const refresh = useRef<() => Promise<void>>(() => Promise.resolve())
  const [refreshing, setRefreshing] = useState(false)

  useEffect(() => {
    let active = true
    mounted.current = true

    const queue = createRefreshQueue(async () => {
      setRefreshing(true)
      try {
        const [enabled, disabled, allPrinters] = await Promise.all([
          apiFetch<Station[]>("/stations/?active=true", { suppressErrorToast: true }),
          apiFetch<Station[]>("/stations/?active=false", { suppressErrorToast: true }),
          apiFetch<PrinterSummary[]>("/printers/", { suppressErrorToast: true }),
        ])
        if (!active) return
        const rows = [...new Map([...enabled, ...disabled].map(s => [s.id, s])).values()]
        setStations(rows.sort((a, b) => a.name.localeCompare(b.name)))
        setPrinters(allPrinters)
        setLoadFailed(false)
      } finally {
        if (active) {
          setLoading(false)
          setRefreshing(false)
        }
      }
    }, error => {
      if (!active) return
      console.error("No se pudieron actualizar estaciones e impresoras", error)
      setLoadFailed(true)
    })
    refresh.current = queue.request

    const recover = () => { void queue.request() }
    const listener = ({type}: WSEventParsed) => {
      if (type === WSEvent.STATION_UPDATED || type === WSEvent.PRINTER_UPDATED) {
        recover()
      }
    }

    wsService.subscribe(listener)
    wsService.connect()
    window.addEventListener("focus", recover)
    window.addEventListener("online", recover)
    // Redis Pub/Sub no conserva mensajes para clientes desconectados.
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

  const fetchData = () => refresh.current()

  const editingConflict = stationChangedSinceEdit(editingStation, stations)

  const resetForm = () => {
    setEditingStation(null)
    setDraft(emptyStationDraft())
  }

  const editStation = (station: Station) => {
    if (operationLock.current || loading || refreshing || loadFailed) return
    const mode = stationMode(station)
    if (mode === null) {
      showToast("La estación no tiene un canal de producción válido.")
      return
    }
    setEditingStation(station)
    setDraft({ name: station.name, mode, printerId: station.printer_id })
    setNotice("")
  }

  const cancelEdit = () => {
    if (operationLock.current) return
    resetForm()
    setNotice("")
  }

  const saveStation = async () => {
    if (operationLock.current || loading || refreshing || loadFailed) return
    if (editingConflict) {
      showToast("La estación cambió durante la edición. Revise los datos antes de volver a editar.")
      return
    }
    const change = buildStationChange(draft, editingStation, printers)
    if (change.kind === "error") {
      showToast(change.message)
      return
    }
    if (change.kind === "unchanged") {
      resetForm()
      setNotice("Sin cambios para guardar.")
      return
    }

    operationLock.current = true
    setSaving(true)
    setNotice("")
    try {
      if (change.kind === "create") {
        await apiFetch("/stations/", {
          method: "POST",
          body: change.payload,
          suppressErrorToast: true
        })
      } else {
        if (!editingStation) return
        await apiFetch(`/stations/${editingStation.id}`, {
          method: "PATCH",
          body: change.payload,
          suppressErrorToast: true
        })
      }
      if (mounted.current) {
        resetForm()
        setNotice(change.kind === "create" ? "Estación creada." : "Estación actualizada.")
      }
    } catch (error) {
      if (mounted.current) reportMutationError(error)
      // Conservar el borrador. Si se perdió la respuesta, comprobar el estado
      // sin reenviar automáticamente la escritura.
    } finally {
      if (mounted.current) {
        await fetchData()
        if (mounted.current) setSaving(false)
      }
      operationLock.current = false
    }
  }

  const setStationActive = async (station: Station) => {
    if (operationLock.current || loading || refreshing || loadFailed) return
    // No mezclar una modificación de estado con un borrador de la misma estación.
    if (editingStation?.id === station.id) {
      showToast("Guarde o cancele la edición antes de cambiar el estado.")
      return
    }
    operationLock.current = true
    setSaving(true)
    setNotice("")
    const action = station.active ? "deactivate" : "activate"
    try {
      await apiFetch(`/stations/${station.id}/${action}`, {
        method: "PATCH",
        suppressErrorToast: true
      })
      if (mounted.current) setNotice(station.active ? "Estación desactivada." : "Estación activada.")
    } catch (error) {
      if (mounted.current) reportMutationError(error)
    } finally {
      if (mounted.current) {
        await fetchData()
        if (mounted.current) setSaving(false)
      }
      operationLock.current = false
    }
  }

  const disabled = loading || saving || loadFailed
  const usesPrinter = draft.mode !== "DIGITAL"
  const activePrinters = printers.filter(p => p.active).sort((a, b) => a.name.localeCompare(b.name))
  const selectedPrinter = printers.find(p => p.id === draft.printerId)
  const selectedUnavailable = draft.printerId !== null && !selectedPrinter?.active
  const change = buildStationChange(draft, editingStation, printers)
  const configurationChanged = editingStation !== null && stationMode(editingStation) !== draft.mode

  const printerLabel = (station: Station) => {
    if (station.printer_id === null) return "—"
    const printer = printers.find(p => p.id === station.printer_id)
    const label = printer?.name ?? `Impresora #${station.printer_id}`
    if (!station.printer_enabled) return `${label} (sin impresión)`
    return printer?.active ? label : `${label} (inactiva o no disponible)`
  }

  return (
    <Page title="Estaciones">
      <Card>
        <form onSubmit={event => { event.preventDefault(); void saveStation() }}>
          <h2>{editingStation ? "Editar estación" : "Nueva estación"}</h2>

          <div className="admin-form-row">
            <label>
              Nombre
              <input
                placeholder="Nombre de la estación"
                value={draft.name}
                disabled={disabled}
                onChange={event => setDraft(current => ({ ...current, name: event.target.value }))}
              />
            </label>

            <label>
              Modalidad de producción
              <select
                value={draft.mode}
                disabled={disabled}
                onChange={event => setDraft(current => ({ ...current, mode: event.target.value as ProductionMode }))}
              >
                <option value="DIGITAL">Digital — pantalla</option>
                <option value="TRADITIONAL">Tradicional — comandas impresas</option>
                <option value="HYBRID">Híbrida — pantalla y comandas</option>
              </select>
            </label>

            {usesPrinter && (
              <label>
                Impresora
                <select
                  value={draft.printerId ?? ""}
                  disabled={disabled}
                  onChange={event => setDraft(current => ({
                    ...current,
                    printerId: event.target.value === "" ? null : Number(event.target.value)
                  }))}
                >
                  <option value="">Seleccionar impresora activa</option>
                  {selectedUnavailable && (
                    <option value={draft.printerId ?? ""} disabled>
                      {selectedPrinter?.name ?? `Impresora #${draft.printerId}`} (inactiva o no disponible)
                    </option>
                  )}
                  {activePrinters.map(printer => (
                    <option key={printer.id} value={printer.id}>{printer.name}</option>
                  ))}
                </select>
              </label>
            )}
          </div>

          {usesPrinter && draft.printerId === null && activePrinters.length > 0 && (
            <p>Selecciona una impresora activa para guardar esta modalidad.</p>
          )}
          {usesPrinter && activePrinters.length === 0 && (
            <p>No hay impresoras activas. Para habilitar o modificar la impresión, registra o activa una impresora.</p>
          )}
          {usesPrinter && selectedUnavailable && (
            <p role="status">
              {editingStation && change.kind !== "error"
                ? "La impresora asignada no está activa. Puedes conservar la configuración y editar sólo el nombre."
                : "La impresora seleccionada ya no está disponible. Selecciona una activa para guardar."}
            </p>
          )}
          {editingConflict && (
            <p role="alert">
              Otro cambio modificó la estación desde que abriste el formulario.
              Tu borrador se conserva, pero no se puede guardar sobre esta versión.
              Anota tus cambios, cancela la edición y vuelve a abrir la estación actualizada.
            </p>
          )}
          {configurationChanged && (
            <p role="status">
              El cambio se aplicará a los próximos despachos. Los ítems ya despachados
              conservarán su modalidad histórica.
              {draft.mode === "DIGITAL" && " Se deshabilitará y desasignará la impresora."}
            </p>
          )}
          <div className="admin-form-row">
            <button className="btn btn-primary" type="submit"
              disabled={disabled || refreshing || editingConflict || change.kind === "error"}>
              {saving ? "Procesando..." : editingStation ? "Actualizar" : "Crear"}
            </button>
            {editingStation && (
              <button type="button" className="btn btn-secondary" disabled={saving}
                onClick={cancelEdit}>
                Cancelar
              </button>
            )}
            <button type="button" className="btn btn-secondary" disabled={loading || saving || refreshing}
              onClick={() => { void fetchData() }}>
              Actualizar lista
            </button>
          </div>
        </form>

        {loading && <p role="status">Cargando estaciones e impresoras...</p>}
        {notice && <p role="status">{notice}</p>}
        {loadFailed && <p role="alert">No se pudo actualizar la lista. Pulsa Actualizar lista antes de continuar.</p>}

        <DataTable>
          <thead>
            <tr>
              <th>Nombre</th>
              <th>Modalidad</th>
              <th>Impresora</th>
              <th>Estado</th>
              <th className="admin-actions-column">Acciones</th>
            </tr>
          </thead>
          <tbody>
            {!loading && !loadFailed && stations.length === 0 && (
              <tr><td colSpan={5} className="admin-table-empty">No hay estaciones</td></tr>
            )}
            {stations.map(station => (
              <tr key={station.id}>
                <td><strong>{station.name}</strong></td>
                <td>{stationModeName(stationMode(station))}</td>
                <td>{printerLabel(station)}</td>
                <td>
                  <span className={station.active ? "status-badge status-badge--active" : "status-badge status-badge--inactive"}>
                    {station.active ? "Activa" : "Inactiva"}
                  </span>
                </td>
                <td>
                  <div className="admin-table-actions">
                    <button type="button" className="btn btn-secondary" disabled={disabled || refreshing}
                      onClick={() => editStation(station)}>Editar</button>
                    <button type="button" className={station.active ? "btn btn-danger" : "btn btn-success"}
                      disabled={disabled || refreshing || editingStation?.id === station.id}
                      onClick={() => { void setStationActive(station) }}>
                      {station.active ? "Desactivar" : "Activar"}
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
