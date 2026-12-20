import { useEffect, useRef, useState } from "react"
import { apiFetch } from "../api"
import { OrderItemStatus } from "../types/orderItemStatus"
import { wsService } from "../services/wsService"
import { OrderStatus } from "../types/orderStatus"
import { useCurrentRole } from "../hooks/useCurrentRole"
import { UserRole } from "../types/userRole"
import { createRefreshQueue } from "../utils/refreshQueue"
import { productionModeLabel } from "../types/productionMode"
import { showToast } from "../utils/showToast"
import { WSEvent } from "../types/webSocketEvents"

import type { WSEventParsed } from "../ws"
import type { Order } from "../types/order"

import bellSound from "../assets/sounds/bell.mp3"

const bell = new Audio(bellSound)

const playSound = () => {
  bell.currentTime = 0
  bell.play().catch(() => {})
}

/**
 * Devuelve el color visual correspondiente al estado
 * de un item de una orden.
 */
const statusColor = (status: OrderItemStatus) => {
    switch (status) {
        case OrderItemStatus.PENDING:
            return "#999"
        case OrderItemStatus.SENT:
            return "orange"
        case OrderItemStatus.READY:
            return "dodgerblue"
        case OrderItemStatus.DELIVERED:
            return "green"
        case OrderItemStatus.IN_PROGRESS:
            return "purple"
        case OrderItemStatus.CANCELLED:
            return "red"
        default:
            return "black"
    }
}

/**
 * Asigna una etiqueta al item dependiendo de su status
 */
function orderItemStatusLabel(
  status: OrderItemStatus
): string {
  switch (status) {
    case OrderItemStatus.PENDING:
      return "Pendiente"

    case OrderItemStatus.SENT:
      return "Enviado"

    case OrderItemStatus.IN_PROGRESS:
      return "Preparando"

    case OrderItemStatus.READY:
      return "Listo"

    case OrderItemStatus.DELIVERED:
      return "Entregado"

    case OrderItemStatus.CANCELLED:
      return "Cancelado"

    default:
      return status
  }
}

/**
 * Calcula cuántos minutos han transcurrido desde
 * la creación de una orden.
 *
 * Si la fecha es inexistente o inválida, devuelve 0.
 */
function orderWaitingMinutes(created_at?: string) {
  if (!created_at) return 0

  const normalized = created_at.replace(" -", "-")
  const created = new Date(normalized)

  if (isNaN(created.getTime())) return 0

  const diff = Date.now() - created.getTime()

  return Math.floor(diff / 60000)
}

/**
 * Determina el color utilizado para indicar visualmente
 * cuánto tiempo lleva esperando una orden.
 */
const waitingColor = (minutes: number) => {
  if (minutes >= 15) return "red"
  if (minutes >= 10) return "orange"

  return "#666"
}

// "Listo" expresa un estado de producción real, no la mera
// posibilidad de confirmar una entrega sin pantalla.
const hasReadyItems = (order: Order) =>
  order.items.some(item =>
    item.status === OrderItemStatus.READY &&
    item.can_mark_delivered === true
  )

const hasTraditionalDeliveries = (order: Order) =>
  order.items.some(item =>
    item.production_mode === "TRADITIONAL" &&
    item.can_mark_delivered === true
  )

const REFRESH_EVENTS = new Set<string>([
  WSEvent.NEW_ITEM,
  WSEvent.ORDER_UPDATED,
  WSEvent.ITEM_READY,
  WSEvent.ITEM_STATUS_CHANGED,
  WSEvent.ORDER_STATUS_CHANGED,
  WSEvent.ORDER_CLOSED
])

export default function Waiter() {
  const role = useCurrentRole()
  const canDeliver = role === UserRole.WAITER
  const [orders, setOrders] = useState<Order[]>([])
  const [loading, setLoading] = useState(true)
  const [refreshFailed, setRefreshFailed] = useState(false)
  const [delivering, setDelivering] = useState(false)
  const deliveryLock = useRef(false)
  const mounted = useRef(false)
  const refresh = useRef<() => Promise<void>>(() => Promise.resolve())

  useEffect(() => {
    mounted.current = true
    let active = true
    const queue = createRefreshQueue(async () => {
      const data = await apiFetch<Order[]>("/orders/active", {
        suppressErrorToast: true
      })
      if (active) {
        setOrders(data)
        setLoading(false)
        setRefreshFailed(false)
      }
    }, error => {
      console.error("No se pudieron actualizar las órdenes", error)
      setLoading(false)
      setRefreshFailed(true)
    })
    refresh.current = queue.request

    const handler = ({ type }: WSEventParsed) => {
      if (!REFRESH_EVENTS.has(type)) return
      // No hacer sonar la campana al despachar una comanda tradicional.
      if (type === WSEvent.ITEM_READY) playSound()
      void queue.request()
    }

    wsService.subscribe(handler)
    const recover = () => { void queue.request() }
    window.addEventListener("focus", recover)
    window.addEventListener("online", recover)
    // Reconcilia estados si se perdió un evento durante una desconexión.
    const timer = window.setInterval(recover, 15000)
    void queue.request()

    return () => {
      active = false
      mounted.current = false
      queue.dispose()
      wsService.unsubscribe(handler)
      window.removeEventListener("focus", recover)
      window.removeEventListener("online", recover)
      window.clearInterval(timer)
    }
  }, [])

  const deliver = async (itemIds: number[]) => {
    if (!canDeliver || refreshFailed || deliveryLock.current || !itemIds.length) return
    // Un único clic válido para la acción, incluso antes de un nuevo render.
    deliveryLock.current = true
    setDelivering(true)

    // El botón colectivo solo incluye READY reales. Las comandas
    // tradicionales SENT se confirman individualmente.
    let failed = 0
    try {
      for (const itemId of itemIds) {
        if (!mounted.current) break
        try {
          await apiFetch(`/order-items/${itemId}/status`, {
            method: "PATCH",
            body: { status: OrderItemStatus.DELIVERED },
            suppressErrorToast: true
          })
        } catch (error) {
          failed += 1
          console.error("No se pudo confirmar la entrega", itemId, error)
          // No seguir enviando cambios si una solicitud no pudo confirmarse.
          break
        }
      }
      if (failed && mounted.current) {
        showToast("No se completó la entrega. Comprueba el estado actualizado.")
      }
    } finally {
      // También reconciliar una respuesta perdida o error de concurrencia.
      await refresh.current()
      deliveryLock.current = false
      if (mounted.current) setDelivering(false)
    }
  }

  const markAsDelivered = async (order: Order, itemId: number) => {
    const item = order.items.find(i => i.id === itemId)
    if (item?.can_mark_delivered !== true) return
    await deliver([itemId])
  }

  const deliverAllReady = async (order: Order) => {
    await deliver(order.items.filter(item =>
      item.status === OrderItemStatus.READY &&
      item.can_mark_delivered === true
    ).map(item => item.id))
  }

  const visibleOrders = orders
    .filter(order =>
      order.status !== OrderStatus.CLOSED &&
      order.status !== OrderStatus.CANCELLED
    )
    .map(order => ({
      ...order,
      items: order.items.filter(item =>
        item.status !== OrderItemStatus.DELIVERED &&
        item.status !== OrderItemStatus.CANCELLED
      )
    }))
    .filter(order => order.items.length > 0)
    .sort((a, b) => new Date(a.created_at).getTime() -
      new Date(b.created_at).getTime())

  const readyOrders = visibleOrders.filter(hasReadyItems)
  const traditionalOrders = visibleOrders.filter(order =>
    !hasReadyItems(order) && hasTraditionalDeliveries(order)
  )
  const cookingOrders = visibleOrders.filter(order =>
    !hasReadyItems(order) && !hasTraditionalDeliveries(order)
  )

  /* =========================
     RENDER
  ========================= */

  const renderOrders = (ordersList: Order[]) =>
    ordersList.map(order => {const minutes = orderWaitingMinutes(order.created_at)
      const ready = hasReadyItems(order)
      return (
        <article
          key={order.id}
          className={
            ready
              ? "waiter-order waiter-order--ready"
              : "waiter-order"
          }
        >
          <header className="waiter-order__header">

            <div>
              <h3>
                Mesa {order.table_number}
                {ready && (
                  <span
                    className="waiter-order__bell"
                    aria-label="Hay platos listos"
                  >
                    🔔
                  </span>
                )}
              </h3>

              <span
                className="waiter-order__time"
                style={{
                  color:
                    waitingColor(minutes)
                }}
              >
                ⏱ {minutes} min
              </span>
            </div>

            {ready && canDeliver && (
              <button
                type="button"
                className="btn btn-success"
                disabled={delivering || refreshFailed}
                onClick={() =>
                  deliverAllReady(order)
                }
              >
                Entregar todos los listos
              </button>
            )}

          </header>

          <div className="waiter-order__items">
            {order.items.map(item => (
              <div
                key={item.id}
                className="waiter-order-item"
              >
                <div className="waiter-order-item__name">
                  <span>
                    {item.product_name}
                    {item.production_mode && (
                      <small style={{ display: "block" }}>
                        {productionModeLabel(item.production_mode)}
                      </small>
                    )}
                  </span>

                  <strong>
                    × {item.quantity}
                  </strong>
                </div>

                <span
                  className="waiter-order-item__status"
                  style={{
                    backgroundColor:
                      statusColor(item.status)
                  }}
                >
                  {orderItemStatusLabel(
                    item.status
                  )}
                </span>

                {canDeliver && item.can_mark_delivered === true && (
                  <button
                    type="button"
                    className="btn btn-success"
                    disabled={delivering || refreshFailed}
                    onClick={() =>
                      markAsDelivered(
                        order, item.id
                      )
                    }
                  >
                    {item.production_mode === "TRADITIONAL"
                      ? "Confirmar entrega"
                      : "Entregar"}
                  </button>
                )}
              </div>
            ))}
          </div>
        </article>
      )
    })

  return (
    <div className="waiter-page">
      <h1>Pantalla de Mozo</h1>
      {loading && <p>Cargando órdenes...</p>}
      {refreshFailed && (
        <div role="alert">
          No se pudieron actualizar las órdenes. Las entregas están deshabilitadas.
          <button type="button" className="btn btn-secondary"
            onClick={() => { void refresh.current() }}>
            Reintentar
          </button>
        </div>
      )}
      {!loading && !refreshFailed && visibleOrders.length === 0 && (
        <div className="waiter-empty">
          <strong>No hay órdenes activas</strong>
          <span>
            Las nuevas órdenes aparecerán aquí.
          </span>
        </div>
      )}
      {readyOrders.length > 0 && (
        <section className="waiter-section waiter-section--ready">
          <div className="waiter-section__header">
            <h2>🔔 Listos para entregar</h2>
            <span>{readyOrders.length}</span>
          </div>

          {renderOrders(readyOrders)}
        </section>
      )}
      {traditionalOrders.length > 0 && (
        <section className="waiter-section">
          <div className="waiter-section__header">
            <h2>Comandas sin pantalla</h2>
            <span>{traditionalOrders.length}</span>
          </div>
          <p>Confirma cada producto únicamente cuando se entregue a la mesa.</p>
          {renderOrders(traditionalOrders)}
        </section>
      )}
      {cookingOrders.length > 0 && (
        <section className="waiter-section">
          <div className="waiter-section__header">
            <h2>⏳ Pendientes / en preparación</h2>
            <span>{cookingOrders.length}</span>
          </div>

          {renderOrders(cookingOrders)}
        </section>
      )}
    </div>
  )

}