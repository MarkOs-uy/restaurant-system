import { useEffect, useRef, useState } from "react"
import { Link } from "react-router-dom"

import { apiFetch } from "../api"
import { OrderItemStatus } from "../types/orderItemStatus"
import { OrderStatus } from "../types/orderStatus"
import { WSEvent } from "../types/webSocketEvents"
import { wsService } from "../services/wsService"
import { readAuth } from "../services/auth"

import { createRefreshQueue } from "../utils/refreshQueue"
import { getPendingCancellations } from "../services/orderCancellation"
import { getApiErrorMessage } from "../utils/handleApiError"
import { showToast } from "../utils/showToast"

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

/**
 * Indica si una orden contiene al menos un item
 * que ya está listo para ser entregado al cliente.
 */
const hasReadyItems = (order: Order) =>
    order.items.some(
        item => item.status === OrderItemStatus.READY
    )


const isDeliveredOrder = (order: Order) =>

    order.items.some(
        item => item.status === OrderItemStatus.DELIVERED
    ) &&

    order.items.every(
        item =>
            item.status === OrderItemStatus.DELIVERED ||
            item.status === OrderItemStatus.CANCELLED
    )


type SyncStatus = "loading" | "ready" | "stale"


export default function Waiter() {

    const [orders, setOrders] = useState<Order[]>([])

    const [syncStatus, setSyncStatus] =
        useState<SyncStatus>("loading")

    const [delivering, setDelivering] = useState(false)

    const ordersRef = useRef<Order[]>([])

    const syncRef = useRef<SyncStatus>("loading")

    const deliveryLock = useRef(false)

    const sessionToken = useRef<string | null>(null)

    const refreshRef =
        useRef<(() => Promise<void>) | null>(null)


    // ---------------------------------------------------
    // Sincronización de las órdenes.
    // ---------------------------------------------------

    useEffect(() => {

        const auth = readAuth()

        const token = auth.token

        if (!token) return

        sessionToken.current = token

        let active = true

        let revision = 0

        let candidate: Order[] | null = null

        let inFlight: AbortController | null = null

        function isCurrent() {

            return (
                active &&
                localStorage.getItem("token") === token
            )
        }

        function publishSync(status: SyncStatus) {

            syncRef.current = status

            setSyncStatus(status)
        }

        const queue = createRefreshQueue(

            async () => {

                candidate = null

                const controller = new AbortController()

                inFlight = controller

                const timeout = setTimeout(
                    () => controller.abort(),
                    10000
                )

                try {

                    const data = await apiFetch<Order[]>(
                        "/orders/active",
                        {
                            signal: controller.signal,
                            cache: "no-store",
                            suppressErrorToast: true,
                            headers: {
                                Authorization: `Bearer ${token}`,
                            },
                        }
                    )

                    if (
                        !Array.isArray(data) ||
                        controller.signal.aborted
                    ) {

                        throw new Error(
                            "Respuesta de órdenes inválida"
                        )
                    }

                    if (isCurrent()) {

                        candidate = data
                    }

                } finally {

                    clearTimeout(timeout)

                    if (inFlight === controller) {

                        inFlight = null
                    }
                }
            },

            error => {

                console.warn(
                    "No se pudieron actualizar las órdenes",
                    error
                )
            }
        )


        async function refresh() {

            if (!isCurrent()) return

            const currentRevision = ++revision

            publishSync("loading")

            await queue.request()

            if (
                !isCurrent() ||
                currentRevision !== revision
            ) return

            if (candidate === null) {

                publishSync("stale")

                return
            }

            ordersRef.current = candidate

            setOrders(candidate)

            publishSync("ready")
        }


        refreshRef.current = refresh

        const handler = ({ type }: WSEventParsed) => {

            switch (type) {

                case WSEvent.ITEM_READY:

                    playSound()

                    void refresh()

                    break

                case WSEvent.NEW_ITEM:
                case WSEvent.ORDER_UPDATED:
                case WSEvent.ITEM_STATUS_CHANGED:
                case WSEvent.ORDER_STATUS_CHANGED:
                case WSEvent.ORDER_CLOSED:

                    void refresh()

                    break
            }
        }

        const handleOnline = () => {

            void refresh()
        }

        const handleVisibility = () => {

            if (document.visibilityState === "visible") {

                void refresh()
            }
        }

        // Respaldo ante eventos WebSocket perdidos.
        const interval = setInterval(
            handleVisibility,
            15000
        )

        wsService.subscribe(handler)

        window.addEventListener("online", handleOnline)

        document.addEventListener(
            "visibilitychange",
            handleVisibility
        )

        void refresh()

        return () => {

            active = false

            sessionToken.current = null

            refreshRef.current = null

            queue.dispose()

            inFlight?.abort()

            clearInterval(interval)

            wsService.unsubscribe(handler)

            window.removeEventListener(
                "online",
                handleOnline
            )

            document.removeEventListener(
                "visibilitychange",
                handleVisibility
            )
        }

    }, [])


    // ---------------------------------------------------
    // Verificar cancelaciones pendientes antes de entregar.
    // ---------------------------------------------------

    function cancellationPreventsDelivery(
        orderId: number
    ): boolean {

        try {

            const pending =
                getPendingCancellations(orderId)

            if (pending.length > 0) {

                showToast(
                    "Verifica primero la cancelación pendiente desde la orden."
                )

                return true
            }

            return false

        } catch {

            showToast(
                "No se puede verificar el registro de cancelaciones."
            )

            return true
        }
    }


    // ---------------------------------------------------
    // Entrega individual o múltiple.
    // ---------------------------------------------------

    async function deliverItems(
        orderId: number,
        itemId: number | null
    ) {

        const token = sessionToken.current

        const sameSession = () => (

            token !== null &&

            sessionToken.current === token &&

            localStorage.getItem("token") === token
        )

        if (
            !token ||
            !sameSession() ||
            deliveryLock.current ||
            syncRef.current !== "ready"
        ) return

        const order = ordersRef.current.find(
            current => current.id === orderId
        )

        if (
            !order ||
            order.status === OrderStatus.CLOSED ||
            order.status === OrderStatus.CANCELLED
        ) return

        const items = order.items.filter(item =>

            item.can_mark_delivered === true &&

            (
                itemId === null

                    ? item.status === OrderItemStatus.READY

                    : item.id === itemId
            )
        )

        if (items.length === 0) return

        deliveryLock.current = true

        setDelivering(true)

        try {

            for (const item of items) {

                if (!sameSession()) break

                if (cancellationPreventsDelivery(orderId)) {

                    break
                }

                await apiFetch(
                    `/order-items/${item.id}/status`,
                    {
                        method: "PATCH",

                        body: {
                            status: OrderItemStatus.DELIVERED,
                        },

                        suppressErrorToast: true,

                        headers: {
                            Authorization: `Bearer ${token}`,
                        },
                    }
                )
            }

        } catch (error) {

            if (sameSession()) {

                showToast(
                    getApiErrorMessage(error) +
                    " Comprueba los estados actualizados."
                )
            }

        } finally {

            try {

                if (sameSession()) {

                    await refreshRef.current?.()
                }

            } finally {

                deliveryLock.current = false

                if (sameSession()) {

                    setDelivering(false)
                }
            }
        }
    }


    // ---------------------------------------------------
    // Clasificación visual de las órdenes.
    // ---------------------------------------------------

    const sortedOrders = [...orders]

        .filter(order =>

            order.status !== OrderStatus.CLOSED &&
            order.status !== OrderStatus.CANCELLED
        )

        .sort((a, b) =>

            new Date(a.created_at).getTime() -
            new Date(b.created_at).getTime()
        )

    const deliveredOrders = sortedOrders.filter(
        isDeliveredOrder
    )

    const operatingOrders = sortedOrders.filter(
        order => !isDeliveredOrder(order)
    )

    const readyOrders = operatingOrders.filter(
        hasReadyItems
    )

    const cookingOrders = operatingOrders.filter(
        order => !hasReadyItems(order)
    )

    const deliveryDisabled =
        delivering || syncStatus !== "ready"


    // ---------------------------------------------------
    // Representación de una orden.
    // ---------------------------------------------------

    const renderOrders = (ordersList: Order[]) =>

        ordersList.map(order => {

            const completed = isDeliveredOrder(order)

            const ready = hasReadyItems(order)

            const minutes =
                orderWaitingMinutes(order.created_at)

            const canDeliverReady = order.items.some(

                item =>
                    item.status === OrderItemStatus.READY &&
                    item.can_mark_delivered === true
            )

            const deliveredUnits = order.items

                .filter(
                    item =>
                        item.status === OrderItemStatus.DELIVERED
                )

                .reduce(
                    (total, item) => total + item.quantity,
                    0
                )

            const visibleItems = order.items.filter(

                item => item.status !== OrderItemStatus.DELIVERED
            )

            return (

                <article
                    key={order.id}
                    className={
                        completed
                            ? "waiter-order waiter-order--delivered"
                            : ready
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

                            {!completed && (

                              <span
                                  className="waiter-order__time"
                                  style={{ color: waitingColor(minutes) }}
                              >
                                  ⏱ {minutes} min
                              </span>

                          )}

                          <span className="waiter-order__delivered">
                              {deliveredUnits} {
                                  deliveredUnits === 1
                                      ? "unidad entregada"
                                      : "unidades entregadas"
                              }
                          </span>

                        </div>

                        <div className="waiter-order__actions">

                            <Link
                                to={`/orders/${order.id}`}
                                className="btn btn-secondary"
                            >
                                Ver orden
                            </Link>

                            {canDeliverReady && (

                                <button
                                    type="button"
                                    className="btn btn-success"
                                    disabled={deliveryDisabled}
                                    onClick={() =>
                                        void deliverItems(order.id, null)
                                    }
                                >
                                    Entregar listos
                                </button>

                            )}

                        </div>

                    </header>

                    {!completed && (

                        <div className="waiter-order__items">

                            {visibleItems.map(item => (

                                <div
                                    key={item.id}
                                    className="waiter-order-item"
                                >

                                    <div className="waiter-order-item__name">

                                        <span>{item.product_name}</span>

                                        <strong>× {item.quantity}</strong>

                                    </div>

                                    <span
                                        className="waiter-order-item__status"
                                        style={{
                                            backgroundColor:
                                                statusColor(item.status),
                                        }}
                                    >
                                        {orderItemStatusLabel(item.status)}
                                    </span>

                                    {item.can_mark_delivered === true && (

                                        <button
                                            type="button"
                                            className="btn btn-success"
                                            disabled={deliveryDisabled}
                                            onClick={() =>
                                                void deliverItems(
                                                    order.id,
                                                    item.id
                                                )
                                            }
                                        >
                                            {item.status === OrderItemStatus.READY
                                                ? "Entregar"
                                                : "Confirmar entrega"}
                                        </button>

                                    )}

                                </div>

                            ))}

                        </div>

                    )}

                </article>
            )
        })


    return (

        <div className="waiter-page">

            <header className="waiter-page__header">

                <h1>Pantalla de Mozo</h1>

                <button
                    type="button"
                    className="btn btn-secondary"
                    disabled={
                        syncStatus === "loading" || delivering
                    }
                    onClick={() => void refreshRef.current?.()}
                >
                    Actualizar
                </button>

            </header>

            {syncStatus === "stale" && (

                <p className="waiter-warning" role="alert">
                    No se pudo actualizar la información.
                    Las entregas están bloqueadas hasta recuperar
                    el estado de las órdenes.
                </p>

            )}

            {syncStatus === "loading" && orders.length === 0 && (

                <p role="status">Consultando órdenes...</p>

            )}

            {sortedOrders.length === 0 && syncStatus === "ready" && (

                <div className="waiter-empty">
                    <strong>No hay órdenes activas</strong>
                    <span>Las nuevas órdenes aparecerán aquí.</span>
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

            {cookingOrders.length > 0 && (

                <section className="waiter-section">

                    <div className="waiter-section__header">
                        <h2>⏳ En curso</h2>
                        <span>{cookingOrders.length}</span>
                    </div>

                    {renderOrders(cookingOrders)}

                </section>

            )}

            {deliveredOrders.length > 0 && (

                <section className="waiter-section waiter-section--delivered">

                    <div className="waiter-section__header">
                        <h2>Entregadas — pendientes de cierre</h2>
                        <span>{deliveredOrders.length}</span>
                    </div>

                    {renderOrders(deliveredOrders)}

                </section>

            )}

        </div>
    )
}