import { useEffect, useRef, useState } from "react"
import { useNavigate, useParams } from "react-router-dom"

import { apiFetch } from "../api"
import { wsService } from "../services/wsService"
import { OrderItemStatus } from "../types/orderItemStatus"
import { WSEvent } from "../types/webSocketEvents"
import { createRefreshQueue } from "../utils/refreshQueue"
import { useCurrentRole } from "../hooks/useCurrentRole"
import { UserRole } from "../types/userRole"
import { showToast } from "../utils/showToast"

import type { KitchenItem } from "../types/kitchen"
import type { Station } from "../types/station"
import type { WSEventParsed } from "../ws"

function orderItemStatusLabel(status: OrderItemStatus): string {
  switch (status) {
    case OrderItemStatus.SENT: return "Enviado"
    case OrderItemStatus.IN_PROGRESS: return "Preparando"
    case OrderItemStatus.READY: return "Listo"
    case OrderItemStatus.PENDING: return "Pendiente"
    case OrderItemStatus.DELIVERED: return "Entregado"
    case OrderItemStatus.CANCELLED: return "Cancelado"
    default: return status
  }
}

function getStatusColor(status: OrderItemStatus): string {
  switch (status) {
    case OrderItemStatus.SENT: return "orange"
    case OrderItemStatus.IN_PROGRESS: return "blue"
    case OrderItemStatus.READY: return "green"
    default: return "black"
  }
}

function getWaitingTime(createdAt: string) {
  const created = new Date(createdAt).getTime()
  if (!Number.isFinite(created)) return ""
  const diff = Math.max(0, Math.floor((Date.now() - created) / 1000))
  return `${Math.floor(diff / 60)}:${String(diff % 60).padStart(2, "0")}`
}

export default function Kitchen() {
  const { stationId } = useParams()
  const station = Number(stationId)
  if (!Number.isSafeInteger(station) || station <= 0) return <p>Estación inválida.</p>
  return <KitchenStationPage key={station} station={station} />
}

function KitchenStationPage({ station }: { station: number }) {
  const navigate = useNavigate()
  const role = useCurrentRole()
  const [items, setItems] = useState<KitchenItem[]>([])
  const [stationName, setStationName] = useState("")
  const [historicalOnly, setHistoricalOnly] = useState(false)
  const [loading, setLoading] = useState(true)
  const [failed, setFailed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [, setClock] = useState(0)
  const lock = useRef(false)
  const mounted = useRef(false)
  const refresh = useRef<() => Promise<void>>(() => Promise.resolve())

  useEffect(() => {
    let active = true
    mounted.current = true
    localStorage.setItem("kitchen_station_id", String(station))

    const queue = createRefreshQueue(async () => {
      const [data, metadata] = await Promise.all([
        apiFetch<KitchenItem[]>(`/kitchen/stations/${station}/items`, { suppressErrorToast: true }),
        apiFetch<Station>(
          `/stations/${station}`, { suppressErrorToast: true }
        )
      ])
      if (active) {
        setItems(data)
        setStationName(metadata.name)
        setHistoricalOnly(!metadata.active || metadata.screen_enabled !== true)
        setLoading(false)
        setFailed(false)
      }
    }, error => {
      console.error("No se pudo sincronizar la estación", error)
      setFailed(true)
      setLoading(false)
    })
    refresh.current = queue.request

    const listener = ({type, data}: WSEventParsed) => {
      if (data && typeof data === "object" &&
          "station_id" in data && data.station_id != null &&
          Number(data.station_id) !== station) return
      switch (type) {
        case WSEvent.STATION_UPDATED:
        case WSEvent.NEW_ITEM:
        case WSEvent.ORDER_UPDATED:
        case WSEvent.ORDER_STATUS_CHANGED:
        case WSEvent.ITEM_STATUS_CHANGED:
          void queue.request()
          break
      }
    }

    wsService.subscribe(listener)
    wsService.connect()
    const recover = () => { void queue.request() }
    window.addEventListener("focus", recover)
    window.addEventListener("online", recover)
    const refreshTimer = window.setInterval(recover, 15000)
    const clockTimer = window.setInterval(() => setClock(n => n + 1), 1000)
    recover()

    return () => {
      active = false
      mounted.current = false
      queue.dispose()
      wsService.unsubscribe(listener)
      window.removeEventListener("focus", recover)
      window.removeEventListener("online", recover)
      window.clearInterval(refreshTimer)
      window.clearInterval(clockTimer)
    }
  }, [station])

  const updateStatus = async (itemId: number, newStatus: OrderItemStatus) => {
    if (role !== UserRole.KITCHEN || failed || lock.current) return
    const item = items.find(i => i.item_id === itemId)
    if (!item ||
      !(item.status === OrderItemStatus.SENT && newStatus === OrderItemStatus.IN_PROGRESS ||
        item.status === OrderItemStatus.IN_PROGRESS && newStatus === OrderItemStatus.READY)) return

    lock.current = true
    setBusy(true)
    try {
      await apiFetch(`/order-items/${itemId}/status`, {
        method: "PATCH",
        body: { status: newStatus },
        suppressErrorToast: true
      })
    } catch (error) {
      console.error("No se pudo confirmar el cambio de estado", error)
      if (mounted.current) showToast("No se pudo confirmar el cambio. Comprueba el estado.")
    } finally {
      await refresh.current()
      lock.current = false
      if (mounted.current) setBusy(false)
    }
  }

  const groupedOrders = items.reduce((acc, item) => {
    if (!acc[item.order_id]) {
      acc[item.order_id] = { table: item.table_number, created_at: item.created_at, items: [] }
    }
    acc[item.order_id].items.push(item)
    return acc
  }, {} as Record<number, {table: number; created_at: string; items: KitchenItem[]}>)

  return (
    <div className="kitchen-page">
      <header className="kitchen-header">
        <div>
          <p>Cocina</p>
          <h1>{stationName}</h1>
          {historicalOnly && <p>Trabajo previo pendiente</p>}
        </div>
        <button type="button" className="btn btn-secondary"
          onClick={() => navigate("/kitchen")}>
          Cambiar estación
        </button>
      </header>
      {failed && (
        <div role="alert">
          No se pudo actualizar la estación.
          <button type="button" className="btn btn-secondary"
            onClick={() => { void refresh.current() }}>Reintentar</button>
        </div>
      )}
      {loading ? <p>Cargando pedidos...</p> : !failed && items.length === 0 ? (
        <div className="kitchen-empty">
          <strong>No hay pedidos pendientes</strong>
          <span>{historicalOnly
            ? "No queda trabajo de pantalla en esta estación."
            : "Los nuevos pedidos aparecerán automáticamente."}</span>
        </div>
      ) : (
        <div className="kitchen-orders">
          {Object.entries(groupedOrders).map(([orderId, order]) => (
            <article key={orderId} className="kitchen-order">
              <header className="kitchen-order__header">
                <h2>Mesa {order.table}</h2>
                {order.created_at && (
                  <span className="kitchen-order__time">⏱ {getWaitingTime(order.created_at)}</span>
                )}
              </header>
              <div className="kitchen-order__items">
                {order.items.map(item => (
                  <div key={item.item_id} className={item.status === OrderItemStatus.SENT
                    ? "kitchen-item kitchen-item--new" : "kitchen-item"}>
                    <div className="kitchen-item__info">
                      <div className="kitchen-item__product">
                        <strong>{item.product_name}</strong>
                        <span>× {item.quantity}</span>
                      </div>
                      {item.notes && <div className="kitchen-item-notes">{item.notes}</div>}
                    </div>
                    <span className="kitchen-item__status"
                      style={{ backgroundColor: getStatusColor(item.status) }}>
                      {orderItemStatusLabel(item.status)}
                    </span>
                    <div className="kitchen-item__action">
                      {role === UserRole.KITCHEN && item.status === OrderItemStatus.SENT && (
                        <button type="button" className="btn btn-kitchen-start"
                          disabled={busy || failed}
                          onClick={() => { void updateStatus(item.item_id, OrderItemStatus.IN_PROGRESS) }}>
                          Iniciar
                        </button>
                      )}
                      {role === UserRole.KITCHEN && item.status === OrderItemStatus.IN_PROGRESS && (
                        <button type="button" className="btn btn-kitchen-ready"
                          disabled={busy || failed}
                          onClick={() => { void updateStatus(item.item_id, OrderItemStatus.READY) }}>
                          Listo
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  )
}
