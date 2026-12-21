import { useEffect, useState } from "react"
import { useNavigate } from "react-router-dom"

import { apiFetch } from "../api"
import { wsService } from "../services/wsService"
import { WSEvent } from "../types/webSocketEvents"
import type { WSEventParsed } from "../ws"
import type { Station } from "../types/station"
import type { KitchenItem } from "../types/kitchen"
import { createRefreshQueue } from "../utils/refreshQueue"

type StationChoice = {
  station: Station
  historicalOnly: boolean
}

export default function KitchenStations() {
  const navigate = useNavigate()
  const [stations, setStations] = useState<StationChoice[]>([])
  const [loading, setLoading] = useState(true)
  const [failed, setFailed] = useState(false)
  const [revision, setRevision] = useState(0)

  useEffect(() => {
    let active = true

    const queue = createRefreshQueue(async () => {
      const [enabled, disabled] = await Promise.all([
        apiFetch<Station[]>("/stations/?active=true", { suppressErrorToast: true }),
        apiFetch<Station[]>("/stations/?active=false", { suppressErrorToast: true })
      ])

      const all = [...new Map([...enabled, ...disabled].map(s => [s.id, s])).values()]

      // Las estaciones activas con pantalla siempre son seleccionables.
      // Las otras sólo si conservan trabajo visible según KitchenService.
      const choices = await Promise.all(all.map(async station => {
        if (station.active && station.screen_enabled === true) {
          return { station, historicalOnly: false }
        }
        const outstanding = await apiFetch<KitchenItem[]>(
          `/kitchen/stations/${station.id}/items`,
          { suppressErrorToast: true }
        )
        return outstanding.length
          ? { station, historicalOnly: true }
          : null
      }))

      if (active) {
        setStations(choices.filter((s): s is StationChoice => s !== null)
          .sort((a, b) => a.station.name.localeCompare(b.station.name)))
        setFailed(false)
        setLoading(false)
      }
    }, error => {
      console.error("No se pudieron cargar las estaciones", error)
      setFailed(true)
      setLoading(false)
    })

    const recover = () => { void queue.request() }
    const listener = ({type}: WSEventParsed) => {
      switch (type) {
        case WSEvent.STATION_UPDATED:
        case WSEvent.NEW_ITEM:
        case WSEvent.ORDER_UPDATED:
        case WSEvent.ORDER_STATUS_CHANGED:
        case WSEvent.ORDER_CLOSED:
        case WSEvent.ITEM_STATUS_CHANGED:
          recover()
          break
      }
    }
    wsService.subscribe(listener)
    wsService.connect()
    const timer = window.setInterval(recover, 30000)
    window.addEventListener("focus", recover)
    window.addEventListener("online", recover)
    recover()

    return () => {
      active = false
      queue.dispose()
      wsService.unsubscribe(listener)
      window.clearInterval(timer)
      window.removeEventListener("focus", recover)
      window.removeEventListener("online", recover)
    }
  }, [revision])

  const selectStation = (station: Station) => {
    localStorage.setItem("kitchen_station_id", String(station.id))
    navigate(`/kitchen/${station.id}`)
  }

  if (loading) return <div style={{ padding: 40 }}><p>Cargando estaciones...</p></div>

  return (
    <div className="kitchen-stations-page">
      <header className="kitchen-stations-header">
        <p>Cocina</p>
        <h1>Elegir estación</h1>
        <button type="button" className="btn btn-secondary"
          onClick={() => { setLoading(true); setRevision(n => n + 1) }}>
          Actualizar
        </button>
      </header>

      {failed ? (
        <div className="kitchen-empty" role="alert">
          <strong>No se pudieron comprobar las estaciones.</strong>
          <span>Utiliza Actualizar para volver a consultar.</span>
        </div>
      ) : stations.length === 0 ? (
        <div className="kitchen-empty">
          <strong>No hay estaciones con pantalla o trabajo pendiente</strong>
          <span>Las estaciones que solo trabajan con comandas no necesitan abrirse aquí.</span>
        </div>
      ) : (
        <div className="kitchen-stations-grid">
          {stations.map(({station, historicalOnly}) => (
            <button key={station.id} type="button" className="kitchen-station-button"
              onClick={() => selectStation(station)}>
              <span>{station.name}</span>
              <small>{historicalOnly ? "Trabajo previo pendiente" : "Abrir estación →"}</small>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
