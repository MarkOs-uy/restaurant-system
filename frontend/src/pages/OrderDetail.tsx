import { useEffect, useRef, useState } from "react"
import { useNavigate, useParams } from "react-router-dom"
import toast from "react-hot-toast"

import {
  dispatchOrder,
  getPendingDispatchOperation
} from "../services/orderDispatch"

import {
  beginCancellation,
  confirmStoredCancellation,
  getPendingCancellations,
  CANCELLATION_STORAGE_CHANGED,
  CancellationOperationChanged,
  isDefinitiveCancellationRejection,
  type PendingCancellation
} from "../services/orderCancellation"

import { handleApiError } from "../utils/handleApiError"
import type { ApiError } from "../types/apiError"

import { apiFetch } from "../api"
import { wsService } from "../services/wsService"
import type { WSEventParsed } from "../ws"

import { moneyToNumber } from "../utils/money"

import { showToast } from "../utils/showToast"

import type {
  AddProductToTableResponse,
  OrderDetail as OrderDetailData,
  RawOrderDetail
} from "../types/order"

import type { 
  CategoryWithProducts,
  RawProduct,
  RawCategoryWithProducts
} from "../types/"

import type { Product } from "../types/product"

import { OrderStatus } from "../types/orderStatus"
import { OrderItemStatus } from "../types/orderItemStatus"
import { PaymentMethod } from "../types/paymentMethod"
import { WSEvent } from "../types/webSocketEvents"
import { useCurrentRole } from "../hooks/useCurrentRole"
import { UserRole } from "../types/userRole"
import { productionModeLabel } from "../types/productionMode"


type CancellationTarget =
  | {
      type: "item"
      itemId: number
      productName: string
      cancelsOrder: boolean
    }
  | {
      type: "order"
    }


/**
 * Eventos WebSocket que pueden modificar la información
 * mostrada en el detalle de una orden.
 */
const ORDER_DETAIL_EVENTS = new Set<string>([
  WSEvent.ORDER_UPDATED,
  WSEvent.ORDER_STATUS_CHANGED,
  WSEvent.ORDER_CLOSED,
  WSEvent.ITEM_STATUS_CHANGED,
  WSEvent.PAYMENT_ADDED,
  WSEvent.PAYMENT_DELETED
])


/**
 * Comprueba que el payload recibido por WebSocket
 * contiene un identificador de orden válido.
 */
function hasOrderId(
  value: unknown
): value is { order_id: number } {
  return (
    typeof value === "object" &&
    value !== null &&
    "order_id" in value &&
    typeof value.order_id === "number"
  )
}


/**
 * Convierte los valores monetarios recibidos desde la API
 * a number para poder utilizarlos de forma segura en la UI.
 */
function normalizeOrder(
  data: RawOrderDetail
): OrderDetailData {
  return {
    ...data,

    items: (data.items ?? []).map(item => ({
      ...item,
      unit_price: moneyToNumber(item.unit_price)
    })),

    payments: (data.payments ?? []).map(payment => ({
      ...payment,
      amount: moneyToNumber(payment.amount)
    })),

    subtotal: moneyToNumber(data.subtotal),
    total: moneyToNumber(data.total),
    total_paid: moneyToNumber(data.total_paid),
    remaining: moneyToNumber(data.remaining),
    discount: moneyToNumber(data.discount)
  }
}

function normalizeProduct(
  product: RawProduct
): Product {
  return {
    ...product,
    price: moneyToNumber(product.price)
  }
}


function orderStatusLabel(status: OrderStatus): string {
  switch (status) {
    case OrderStatus.OPEN:
      return "Abierta"

    case OrderStatus.SENT:
      return "Enviada"

    case OrderStatus.IN_PROGRESS:
      return "Preparando"

    case OrderStatus.READY:
      return "Lista"

    case OrderStatus.CLOSED:
      return "Cerrada"

    case OrderStatus.CANCELLED:
      return "Cancelada"
    
    default:
      return status
  }
}

function paymentMethodLabel(method: PaymentMethod): string {
  switch (method) {
    case PaymentMethod.CASH:
      return "Efectivo"

    case PaymentMethod.CARD:
      return "Tarjeta"

    case PaymentMethod.TRANSFER:
      return "Transferencia"

    case PaymentMethod.OTHER:
      return "Otra forma de pago"

    default:
      return method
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

function getItemStatusColor(
  status: OrderItemStatus
): string {
  switch (status) {
    case OrderItemStatus.PENDING:
      return "var(--status-draft)"

    case OrderItemStatus.SENT:
      return "var(--status-sent)"

    case OrderItemStatus.IN_PROGRESS:
      return "var(--status-inprogress)"

    case OrderItemStatus.READY:
      return "var(--status-ready)"

    case OrderItemStatus.DELIVERED:
      return "var(--status-delivered)"

    case OrderItemStatus.CANCELLED:
      return "var(--color-danger)"

    default:
      return "var(--color-text-secondary)"
  }
}

// Un identificador distinto crea una instancia nueva. Las respuestas
// de la pantalla anterior no pueden modificar el estado de la nueva.
export default function OrderDetail() {
  const { orderId, tableId } = useParams()

  return (
    <OrderDetailPage
      key={JSON.stringify([orderId, tableId])}
      orderId={orderId}
      tableId={tableId}
    />
  )
}

type OrderDetailPageProps = {
  orderId: string | undefined
  tableId: string | undefined
}

const DISPATCH_STORAGE_CHANGED = "marcha:dispatch-storage-changed"

function isApiError(error: unknown): error is ApiError {
  if (typeof error !== "object" || error === null) return false

  const data = error as Record<string, unknown>

  return (
    typeof data.status === "number" &&
    typeof data.message === "string"
  )
}

function OrderDetailPage({ orderId, tableId }: OrderDetailPageProps) {

  const id = orderId ? Number(orderId) : null

  const navigate = useNavigate()

  const [order, setOrder] = useState<OrderDetailData | null>(null)

  const [loading, setLoading] = useState(true)

  const [categories, setCategories] = useState<CategoryWithProducts[]>([])

  const [openCategory, setOpenCategory] = useState<number | null>(null)

  const [paymentAmount, setPaymentAmount] = useState("")

  const [quantities, setQuantities] = useState<Record<number, number>>({})

  const [discount, setDiscount] = useState("")

  const [notes, setNotes] = useState<Record<number, string>>({})

  const [openNotes, setOpenNotes] = useState<Record<number, boolean>>({})

  const [discountType, setDiscountType] = useState<"amount" | "percent">("amount")

  const updating = useRef(false)
  const role = useCurrentRole()
  const canDeliver = role === UserRole.WAITER
  const deliveryLock = useRef(false)
  const [delivering, setDelivering] = useState(false)
  const [deliverySyncFailed, setDeliverySyncFailed] = useState(false)

  const [cancellationTarget, setCancellationTarget] = useState<CancellationTarget | null>(null)

  const [cancellationReason, setCancellationReason] = useState("")

  const [cancelling, setCancelling] = useState(false)
  const cancellationLock = useRef(false)
  const [pendingCancellations, setPendingCancellations] =
    useState<PendingCancellation[]>([])
  const [cancellationStorageError, setCancellationStorageError] = useState(false)
  const [cancellationSyncFailed, setCancellationSyncFailed] = useState(false)
  const canCancelOrders = role === UserRole.ADMIN || role === UserRole.WAITER
  const cancellationBlocksOrder = canCancelOrders && (
    cancelling || pendingCancellations.length > 0 ||
    cancellationStorageError || cancellationSyncFailed
  )

  const [sendingToKitchen, setSendingToKitchen] = useState(false)

  const [pendingDispatchOperation, setPendingDispatchOperation] =
    useState<string | null>(null)

  const dispatchInProgress = useRef(false)

  const mounted = useRef(false)

  const orderRequestSequence = useRef(0)

  useEffect(() => {
    mounted.current = true

    return () => {
      mounted.current = false
      orderRequestSequence.current += 1
    }
  }, [])

  /**
   * Recupera el UUID sin enviar nada automáticamente. Escucha los cambios
   * de otras pestañas y los despachos que finalicen tras una navegación.
   */
  useEffect(() => {
    const syncPendingDispatch = () => {
      if (!id) {
        setPendingDispatchOperation(null)
        return
      }

      try {
        setPendingDispatchOperation(
          getPendingDispatchOperation(id)
        )
      } catch (error) {
        console.error("No se pudo leer el UUID pendiente", error)
        // El envío también comprobará el almacenamiento y no realizará
        // una solicitud si no puede conservar su identificador.
      }
    }

    syncPendingDispatch()

    window.addEventListener("storage", syncPendingDispatch)
    window.addEventListener("focus", syncPendingDispatch)
    window.addEventListener(DISPATCH_STORAGE_CHANGED, syncPendingDispatch)

    return () => {
      window.removeEventListener("storage", syncPendingDispatch)
      window.removeEventListener("focus", syncPendingDispatch)
      window.removeEventListener(DISPATCH_STORAGE_CHANGED, syncPendingDispatch)
    }
  }, [id])

  // Recuperación explícita, también en órdenes terminales. Los eventos
  // de producción refrescan la vista, pero NO confirman una identidad UUID.
  useEffect(() => {
    const sync = () => {
      if (!id || !canCancelOrders) {
        setPendingCancellations([])
        setCancellationStorageError(false)
        return
      }
      try {
        setPendingCancellations(getPendingCancellations(id))
        setCancellationStorageError(false)
      } catch (error) {
        setPendingCancellations([])
        setCancellationStorageError(true)
        console.error("No se pudo leer la cancelación pendiente", error)
      }
    }
    sync()
    const events = ["storage", "focus", "online", "authChanged", CANCELLATION_STORAGE_CHANGED]
    events.forEach(event => window.addEventListener(event, sync))
    return () => events.forEach(event => window.removeEventListener(event, sync))
  }, [id, canCancelOrders])

  useEffect(() => {
    if (pendingCancellations.length > 0 && !cancellationLock.current) {
      setCancellationTarget(null)
      setCancellationReason("")
    }
  }, [pendingCancellations.length])

  // Consultar almacenamiento en el momento de actuar: el estado de React
  // puede no haber recibido todavía el evento de otra pestaña.
  const cancellationPreventsMutation = (): boolean => {
    if (!canCancelOrders || !id) return false
    if (cancellationLock.current || cancellationSyncFailed) return true
    try {
      const pending = getPendingCancellations(id)
      setPendingCancellations(pending)
      setCancellationStorageError(false)
      if (pending.length > 0) {
        showToast("Verifica primero la cancelación pendiente.")
        return true
      }
      return false
    } catch (error) {
      setCancellationStorageError(true)
      showToast("No se puede acceder al registro de cancelaciones.")
      return true
    }
  }

  /**
   * Obtiene la orden actual desde el backend y normaliza
   * sus valores monetarios.
   *
   * El backend permanece como fuente de verdad.
   */
  const fetchOrder = async (silent = false): Promise<void> => {
    if (!id || !mounted.current) return

    const requestId = ++orderRequestSequence.current

    const isCurrent = () =>
      mounted.current &&
      requestId === orderRequestSequence.current

    try {
      const data = await apiFetch<RawOrderDetail>(
        `/orders/${id}`,
        { suppressErrorToast: true }
      )

      if (isCurrent()) {
        setOrder(normalizeOrder(data))
        setDeliverySyncFailed(false)
        setCancellationSyncFailed(false)
      }
    } catch (error: unknown) {
      if (!isCurrent()) return

      if (!silent) {
        if (isApiError(error)) {
          handleApiError(error)
        } else {
          showToast("No se pudo actualizar la orden")
        }
      }

      throw error
    } finally {
      if (isCurrent()) {
        setLoading(false)
      }
    }
  }

  /**
   * Carga las categorías activas junto con sus productos
   * disponibles para agregar a la orden.
   */
  const fetchCategories = async () => {
    const data = await apiFetch<RawCategoryWithProducts[]>("/categories/with-products")
    setCategories(
      data.map(category => ({...category, products: category.products.map(normalizeProduct)}))
    )
  }

  /**
   * Agrega un producto a la orden.
   *
   * Si todavía no existe una orden para la mesa,
   * el backend la crea y devuelve su identificador.
   */
  const addProduct = async (productId: number) => {
    if (cancellationPreventsMutation()) return
    const quantity = quantities[productId] || 1
    const note = notes[productId]?.trim() || null

    if (order?.status === OrderStatus.CLOSED) {
      showToast("No se pueden agregar productos a una orden cerrada")
      return
    }

    if (order?.status === OrderStatus.CANCELLED) {
      showToast("No se pueden agregar productos a una orden cancelada")
      return
    }
    
    if (!orderId) {
      if (!tableId) return

      const data = await apiFetch<AddProductToTableResponse>(
          `/tables/${tableId}/add-product`,
          {
            method: "POST",
            body: {
              product_id: productId,
              quantity,
              notes: note
            }
          }
        )
      setQuantities(current => ({...current, [productId]: 1}))
      setNotes(current => ({...current, [productId]: ""}))
      setOpenNotes(current => ({...current, [productId]: false}))

      navigate(`/orders/${data.order_id}`)
      return
    }

    await apiFetch(`/orders/${orderId}/items`,
      {
        method: "POST",
        body: {
          product_id: productId,
          quantity,
          notes: note
        }
      }
    )

    setQuantities(current => ({...current, [productId]: 1}))
    setNotes(current => ({...current, [productId]: ""}))
    setOpenNotes(current => ({...current, [productId]: false}))

    await fetchOrder()
  }


  /**
   * Elimina un ítem pendiente de la orden.
   *
   * Si se trata del último ítem activo, solicita confirmación
   * porque su eliminación puede cancelar la orden completa.
   */
  const removeItem = async (
    orderId: number,
    itemId: number
  ) => {
    if (!order) return
    if (cancellationPreventsMutation()) return

    const activeItems = order.items.filter(
      item =>
        item.status !== OrderItemStatus.CANCELLED
    )

    const isLastActiveItem =
      activeItems.length === 1 &&
      activeItems[0].id === itemId

    if (
      isLastActiveItem &&
      !window.confirm(
        "Este es el único producto de la orden.\n\n" +
        "Al eliminarlo se cancelará la orden.\n" +
        "¿Desea continuar?"
      )
    ) {
      return
    }

    try {
      await apiFetch(
        `/orders/${orderId}/items/${itemId}`,
        {
          method: "DELETE"
        }
      )

      await fetchOrder()
    } catch {
      // apiFetch ya mostró el error.
    }
  }
  /**
   * Actualiza la cantidad de un ítem pendiente.
   *
   * El ref evita enviar modificaciones concurrentes
   * mientras una actualización anterior sigue en curso.
   */
  const updateQuantity = async (itemId: number, quantity: number) => {
    if (cancellationPreventsMutation()) return
    if (updating.current) return
    updating.current = true
    try {
      await apiFetch(`/orders/order-items/${itemId}?quantity=${quantity}`,{method: "PATCH"})
      await fetchOrder()
    } finally {
      updating.current = false
    }
  }

  /**
   * Confirma la entrega de un ítem elegible según la API.
   */
  const markDelivered = async (itemId: number) => {
    if (cancellationPreventsMutation()) return
    if (
      !canDeliver || deliveryLock.current || deliverySyncFailed ||
      order?.status === OrderStatus.CLOSED ||
      order?.status === OrderStatus.CANCELLED ||
      order?.items.find(item => item.id === itemId)?.can_mark_delivered !== true
    ) return

    deliveryLock.current = true
    setDelivering(true)
    setDeliverySyncFailed(true)

    try {
      await apiFetch(`/order-items/${itemId}/status`, {
        method: "PATCH",
        body: { status: OrderItemStatus.DELIVERED },
        suppressErrorToast: true
      })
      // PATCH confirmado: evitar una segunda entrega aunque falle el GET.
      if (mounted.current) {
        setOrder(current => current ? {
          ...current,
          items: current.items.map(item => item.id === itemId ? {
            ...item,
            status: OrderItemStatus.DELIVERED,
            can_mark_delivered: false
          } : item)
        } : current)
      }
    } catch (error) {
      if (mounted.current) {
        if (isApiError(error)) handleApiError(error)
        else showToast("No se pudo confirmar la entrega. Comprueba el estado.")
      }
    } finally {
      // Tanto éxito como error: la API devuelve el estado definitivo.
      try {
        await fetchOrder(true)
      } catch (error) {
        if (mounted.current) {
          setDeliverySyncFailed(true)
          console.error("No se pudo actualizar después de la entrega", error)
          showToast("Actualiza la orden antes de confirmar otra entrega.")
        }
      }
      deliveryLock.current = false
      if (mounted.current) setDelivering(false)
    }
  }

  /**
   * Registra un pago para la orden actual.
   */
  const registerPayment = async (method: PaymentMethod) => {
    if (cancellationPreventsMutation()) return
    if (!id) return

    const amount = Number(paymentAmount)

    if (!Number.isFinite(amount) || amount <= 0) {
      alert("El pago debe ser mayor a 0")
      return
    }
    await apiFetch(`/orders/${id}/payments`,
      {method: "POST", body: {amount, method}}
    )
    await fetchOrder()
  }

  /**
   * Elimina un pago registrado mientras la orden
   * todavía permanece abierta.
   */
  const cancelPayment = async (paymentId: number) => {
    if (cancellationPreventsMutation()) return
    await apiFetch(`/orders/payments/${paymentId}`,{method: "DELETE"})
    await fetchOrder()
  }

  /**
   * Cierra una orden que cumple las reglas de negocio
   * de pago completo e ítems entregados.
   */
  const closeOrder = async () => {
    if (cancellationPreventsMutation()) return
    if (!id) return
    await apiFetch(`/orders/${id}/close`,{method: "POST"})
    await fetchOrder()
  }

  /**
   * Envía todos los ítems pendientes de la orden
   * hacia sus respectivas estaciones de producción.
   */
  const sendToKitchen = async () => {
    if (
      !id ||
      !Number.isSafeInteger(id) ||
      id <= 0 ||
      dispatchInProgress.current ||
      !mounted.current
    ) return

    // Evita una operación nueva si el botón mostraba que existía un
    // despacho pendiente y otro componente/pestaña ya lo resolvió.
    try {
      const storedOperation = getPendingDispatchOperation(id)

      if (storedOperation !== pendingDispatchOperation) {
        setPendingDispatchOperation(storedOperation)
        showToast("El estado del despacho cambió. Comprueba la orden.")
        try {
          await fetchOrder(true)
        } catch (error) {
          console.error("No se pudo actualizar la orden", error)
        }
        return
      }

      // Un despacho ya pendiente puede verificarse aunque exista una
      // cancelación pendiente; no iniciar uno nuevo mientras ésta se resuelve.
      if (cancellationLock.current || (!storedOperation && cancellationPreventsMutation())) return

      const terminal =
        order?.status === OrderStatus.CLOSED ||
        order?.status === OrderStatus.CANCELLED

      if (
        !storedOperation &&
        (
          !order ||
          order.id !== id ||
          terminal ||
          !order.items.some(item => item.status === OrderItemStatus.PENDING)
        )
      ) return
    } catch (error) {
      console.error("No se pudo acceder al almacenamiento del despacho", error)
      showToast("No se puede conservar el identificador del despacho.")
      return
    }

    // No debe haber await entre esta comprobación y la adquisición.
    dispatchInProgress.current = true
    setSendingToKitchen(true)

    try {
      await dispatchOrder(id)

      if (mounted.current) {
        toast.success("Despacho confirmado")

        // Un fallo al actualizar la vista NO invalida el despacho.
        try {
          await fetchOrder(true)
        } catch (error) {
          if (mounted.current) {
            console.error("Despacho confirmado; falló la actualización", error)
            showToast("Despacho registrado. Actualiza la orden.")
          }
        }
      }
    } catch (error: unknown) {
      if (mounted.current) {
        const code =
          typeof error === "object" && error !== null
            ? (error as Record<string, unknown>).code
            : undefined

        if (code === "order_dispatch_idempotency_conflict") {
          showToast(
            "Conflicto de despacho. Solicita la revisión de la operación pendiente."
          )
        } else if (isApiError(error) && (error.status ?? 500) < 500) {
          handleApiError(error)
        } else {
          console.error("No se pudo iniciar o confirmar el despacho", error)
          showToast(
            "No se pudo confirmar el despacho. Reintenta para resolver la operación pendiente."
          )
        }
      }
    } finally {
      if (mounted.current) {
        try {
          setPendingDispatchOperation(
            getPendingDispatchOperation(id)
          )
        } catch (error) {
          console.error("No se pudo recuperar el UUID pendiente", error)
        }

        setSendingToKitchen(false)
      }

      dispatchInProgress.current = false

      // El evento storage del navegador no se dispara en la misma
      // pestaña que escribió. Avisamos también al nuevo componente si
      // el usuario volvió a entrar en la orden durante la petición.
      window.dispatchEvent(new Event(DISPATCH_STORAGE_CHANGED))
    }
  }

  /**
   * Abre y Cierra el modal de Cancelación de items y ordenes
   */
  const openItemCancellation = (itemId: number, productName: string) => {
    if (!canCancelOrders || !order || orderLocked || cancellationPreventsMutation()) return
    const activeItems = items.filter(
      item =>
        item.status !== OrderItemStatus.CANCELLED
    )

    setCancellationReason("")

    setCancellationTarget({
      type: "item",
      itemId,
      productName,
      cancelsOrder: activeItems.length === 1
    })
  }

  const openOrderCancellation = () => {
    if (!canCancelOrders || !order || orderLocked || cancellationPreventsMutation()) return
    setCancellationReason("")
    setCancellationTarget({type: "order"})
  }

  const closeCancellationModal = () => {
    if (cancellationLock.current) return
    setCancellationTarget(null)
    setCancellationReason("")
  }

  /**
   * Confirma la cancelación
   */
  const confirmCancellation = async (retry?: PendingCancellation) => {
    if (!id || !canCancelOrders || cancellationLock.current || !mounted.current) return
    if (dispatchInProgress.current || deliveryLock.current || updating.current) {
      showToast("Espera a que termine la operación en curso.")
      return
    }
    if (!retry) {
      if (!order || order.id !== id || orderLocked || !cancellationTarget) return
      if (!cancellationReason.trim() || cancellationReason.trim().length > 500) {
        showToast("Indica un motivo de cancelación de hasta 500 caracteres.")
        return
      }
      if (cancellationPreventsMutation()) return
    }

    // Se adquiere antes de escribir localStorage y antes del primer await.
    cancellationLock.current = true
    setCancelling(true)
    let operation: PendingCancellation | undefined = retry

    try {
      if (!operation) {
        // No iniciar una cancelación nueva si hay un despacho sin confirmar.
        // Los replays existentes pueden resolverse independientemente.
        if (getPendingDispatchOperation(id) !== null) {
          showToast("Verifica primero el despacho pendiente.")
          return
        }
        if (!cancellationTarget) return
        operation = beginCancellation(
          id,
          cancellationTarget.type === "item" ? cancellationTarget.itemId : null,
          cancellationReason
        )
      }

      // Ya quedó persistida la intención: el panel de recuperación sustituye
      // al modal. No volver a pedir ni modificar el motivo en un reintento.
      setCancellationTarget(null)
      setCancellationReason("")
      await confirmStoredCancellation(operation)

      if (mounted.current) {
        toast.success("Cancelación confirmada")
        setCancellationSyncFailed(true)
        try {
          await fetchOrder(true)
        } catch (error) {
          if (mounted.current) {
            console.error("Cancelación confirmada; falló la actualización", error)
            showToast("Cancelación registrada. Actualiza la orden.")
          }
        }
      }
    } catch (error: unknown) {
      if (!mounted.current) return
      if (error instanceof CancellationOperationChanged) {
        showToast("La cancelación pendiente cambió. Comprueba la orden.")
        setCancellationSyncFailed(true)
        await fetchOrder(true).catch(console.error)
      } else if (!operation) {
        console.error("No se pudo conservar la cancelación", error)
        showToast("No se inició la cancelación. Comprueba el almacenamiento.")
      } else if (isDefinitiveCancellationRejection(error)) {
        handleApiError(error)
        setCancellationSyncFailed(true)
        await fetchOrder(true).catch(console.error)
      } else if (isApiError(error) && error.code === "order_cancellation_idempotency_conflict") {
        showToast("Conflicto de cancelación. Solicita revisión al administrador.")
      } else if (isApiError(error) && (error.status === 401 || error.status === 403)) {
        showToast("No se pudo verificar la cancelación con esta sesión.")
      } else {
        console.error("No se pudo confirmar la cancelación", error)
        showToast("Cancelación sin confirmar. Verifica la operación pendiente.")
      }
    } finally {
      cancellationLock.current = false
      if (mounted.current) {
        setCancelling(false)
      }
      window.dispatchEvent(new Event(CANCELLATION_STORAGE_CHANGED))
    }
  }

  /**
   * Estados en los que es posible cancelar el item
   */
  const canCancelItem = (status: OrderItemStatus): boolean =>
    status === OrderItemStatus.SENT ||
    status === OrderItemStatus.IN_PROGRESS ||
    status === OrderItemStatus.READY



  /**
   * El catálogo no depende de la orden,
   * por lo que se carga una sola vez.
   */
  useEffect(() => {
    void fetchCategories().catch(error => {
      console.error("No se pudo cargar el catálogo", error)
    })
  }, [])

  /**
   * Carga el detalle cuando existe una orden.
   * Si todavía estamos creando una orden desde una mesa,
   * simplemente habilita la pantalla.
   */
  useEffect(() => {
    if (id) {
      setLoading(true)

      void fetchOrder().catch(error => {
        console.error("No se pudo cargar la orden", error)
      })
    } else {
      setOrder(null)
      setLoading(false)
    }
  }, [id])


  /**
   * Mantiene sincronizado el detalle ante cambios
   * realizados desde otras terminales.
   */
  useEffect(() => {
    if (!id) return

    const handler = ({type, data}: WSEventParsed) => {
      if (!ORDER_DETAIL_EVENTS.has(type)) {
        return
      }
      console.log("WS EVENT:", type, data)
      if (
        !hasOrderId(data) ||
        data.order_id !== id
      ) {
        return
      }

      void fetchOrder().catch(error => {
        console.error("No se pudo sincronizar la orden", error)
      })
    }
    wsService.subscribe(handler)
    const recover = () => { void fetchOrder(true).catch(console.error) }
    window.addEventListener("focus", recover)
    window.addEventListener("online", recover)
    const timer = window.setInterval(recover, 15000)
    return () => {
      window.clearInterval(timer)
      wsService.unsubscribe(handler)
      window.removeEventListener("focus", recover)
      window.removeEventListener("online", recover)
    }
  }, [id])


  /**
   * Propone por defecto pagar exactamente
   * el saldo pendiente de la orden.
   */
  useEffect(() => {
    if (!order) return
    setPaymentAmount(order.remaining.toFixed(2))
  }, [order?.remaining])

  if (loading) return <p>Cargando...</p>

  const items = order?.items ?? []
  const remaining = order?.remaining ?? 0
  const status = order?.status
  const total = order?.total ?? 0
  const subtotal = order?.subtotal ?? 0
  const total_paid = order?.total_paid ?? 0
  const payments = order?.payments ?? []
  const allDelivered =
    items.some(i => i.status === OrderItemStatus.DELIVERED) &&
    items.every(i =>
      i.status === OrderItemStatus.DELIVERED ||
      i.status === OrderItemStatus.CANCELLED
    )
  const canClose =
    remaining === 0 &&
    allDelivered &&
    status !== OrderStatus.CLOSED &&
    status !== OrderStatus.CANCELLED &&
    !delivering &&
    !deliverySyncFailed &&
    !cancellationBlocksOrder
  const hasPendingItems =
    items.some(i => i.status === OrderItemStatus.PENDING)

  const hasUnresolvedDispatch = pendingDispatchOperation !== null

  const getStatusColor = () => {
    switch (status) {
      case OrderStatus.OPEN:
        return "green"

      case OrderStatus.SENT:
        return "orange"

      case OrderStatus.IN_PROGRESS:
        return "blue"

      case OrderStatus.READY:
        return "purple"

      case OrderStatus.CLOSED:
        return "gray"

      case OrderStatus.CANCELLED:
        return "red"

      default:
        return "black"
    }
  }

  /**
   * Condiciones para desabilitar descuentos y agregar productos
   */
  const orderLocked = order?.status === OrderStatus.CLOSED || order?.status === OrderStatus.CANCELLED || cancellationBlocksOrder

  /**
   * Persiste el descuento monetario aplicado a la orden.
   */
  const setOrderDiscount = async (amount: number) => {
    if (cancellationPreventsMutation()) return
    if (!order) return
    await apiFetch(`/orders/${order.id}/discount?discount=${amount}`,{method: "PUT"})
    setDiscount("")
    await fetchOrder()
  }

  /**
   * Convierte, cuando corresponde, un porcentaje
   * en un importe monetario y aplica el descuento.
   */
  const applyDiscount = async () => {
    if (!order || discount.trim() === "") {
      return
    }
    if (
      !order ||
      order.status === OrderStatus.CLOSED ||
      order.status === OrderStatus.CANCELLED
    ) {
      showToast("No se puede modificar una orden cerrada")
      return
    }
    let finalDiscount = Number(discount)
    if (
      !Number.isFinite(finalDiscount) ||
      finalDiscount < 0
    ) {
      alert("Descuento inválido")
      return
    }
    if (
      discountType === "percent"
    ) {
      finalDiscount =
        (order.subtotal * finalDiscount) / 100
    }
    await setOrderDiscount(finalDiscount)
  }


  /**
   * Elimina cualquier descuento existente.
   */
  const removeDiscount = async () => {await setOrderDiscount(0)}

  
  return (

    <div className="order-detail-page">
      <main className="order-detail-main">
        <header className="order-detail-header">

          <div>
            <p className="order-detail-header__eyebrow">
              Mesa {order?.table_number ?? tableId}
            </p>

            <h1>
              {order
                ? `Orden #${order.id}`
                : "Nueva orden"}
            </h1>
          </div>

          {order && (
            <span
              className="order-status-badge"
              style={{
                color: getStatusColor(),
                borderColor: getStatusColor()
              }}
            >
              {orderStatusLabel(order.status)}
            </span>
          )}

        </header>

        {order?.status === OrderStatus.DRAFT && (
          <div className="order-draft-notice">
            🧾 Agrega productos para iniciar la orden.
          </div>
        )}

        {canCancelOrders && cancellationStorageError && (
          <div className="order-section" role="alert">
            No se puede leer el registro local de cancelaciones.
            No borres sus datos; comprueba el almacenamiento o solicita asistencia.
            <button type="button" className="btn btn-secondary"
              onClick={() => window.dispatchEvent(new Event(CANCELLATION_STORAGE_CHANGED))}>
              Volver a comprobar
            </button>
          </div>
        )}

        {canCancelOrders && pendingCancellations.length > 0 && (
          <section className="order-section" aria-label="Cancelaciones pendientes">
            <h2>Cancelación sin confirmar</h2>
            <p role="status">Verifica el resultado con el mismo motivo e identificador. Si aún no se registró, se completará la solicitud original.</p>
            {pendingCancellations.map(operation => (
              <div key={operation.operationId} className="order-draft-notice">
                <p>
                  <strong>
                    {operation.itemId === null
                      ? "Orden completa"
                      : items.find(item => item.id === operation.itemId)?.product_name ??
                        `Ítem #${operation.itemId}`}
                  </strong>
                </p>
                <p>Motivo: {operation.reason}</p>
                <button type="button" className="btn btn-danger"
                  disabled={cancelling || sendingToKitchen || delivering || cancellationStorageError}
                  aria-busy={cancelling}
                  onClick={() => { void confirmCancellation(operation) }}>
                  {cancelling ? "Verificando..." : "Verificar cancelación"}
                </button>
              </div>
            ))}
          </section>
        )}

        {canCancelOrders && cancellationSyncFailed && (
          <div className="order-section" role="status">
            Actualiza la orden para continuar.
            <button type="button" className="btn btn-secondary"
              onClick={() => { void fetchOrder().catch(console.error) }}>
              Actualizar orden
            </button>
          </div>
        )}

        {/* PEDIDO */}
        <section className="order-section">
          <div className="order-section__header">
            <h2>Pedido</h2>

            <span>
              {items.length} ítem
              {items.length !== 1 ? "s" : ""}
            </span>
          </div>
          {deliverySyncFailed && !delivering && (
            <div role="alert">
              Actualiza la orden antes de confirmar otra entrega.
              <button type="button" className="btn btn-secondary"
                onClick={() => { void fetchOrder().catch(console.error) }}>
                Actualizar orden
              </button>
            </div>
          )}
          <div className="order-items">
            {items.map(item => (
              <div
                key={item.id}
                className={
                  item.status === OrderItemStatus.CANCELLED
                    ? "order-item order-item--cancelled"
                    : "order-item"
                }
              >
                <div className="order-item__info">
                  <div className="order-item__name">
                    {item.product_name}
                  </div>

                  {item.production_mode && (
                    <small>{productionModeLabel(item.production_mode)}</small>
                  )}
                  {item.notes && (
                    <div className="order-item__notes">
                      {item.notes}
                    </div>
                  )}
                </div>

                {item.status === OrderItemStatus.PENDING && (
                  <div className="order-item__quantity">
                    <button
                      className="btn btn-icon"
                      disabled={orderLocked}
                      onClick={() => updateQuantity(item.id, Math.max(1, item.quantity - 1))}
                    >
                      −
                    </button>

                    <strong>{item.quantity}</strong>

                    <button
                      className="btn btn-icon"
                      disabled={orderLocked}
                      onClick={() => updateQuantity(item.id, item.quantity + 1)}
                    >
                      +
                    </button>
                  </div>
                )}

                <div className="order-item__price">
                  <span>
                    ${(item.quantity * item.unit_price).toFixed(2)}
                  </span>
                </div>

                <div className="order-item__status">
                  <strong
                    style={{color: getItemStatusColor(item.status)
                    }}
                  >
                    {orderItemStatusLabel(item.status)}
                  </strong>
                </div>
                
                <div className="order-item__actions">
                  {item.status === OrderItemStatus.PENDING && (
                    <button
                      type="button"
                      className="btn btn-icon btn-danger"
                      title="Eliminar ítem"
                      disabled={orderLocked}
                      onClick={() => {if (order) {void removeItem(order.id, item.id)}}}
                    >
                      ❌
                    </button>
                  )}

                  {canCancelOrders && !orderLocked && canCancelItem(item.status) && (
                    <button
                      className="btn btn-danger"
                      onClick={() => openItemCancellation(item.id, item.product_name)}
                    >
                      Cancelar
                    </button>
                  )}

                  {canDeliver && !orderLocked && item.can_mark_delivered === true && (
                    <button
                      type="button"
                      className="btn btn-primary"
                      disabled={delivering || deliverySyncFailed}
                      onClick={() => { void markDelivered(item.id) }}
                    >
                      {item.production_mode === "TRADITIONAL"
                        ? "Confirmar entrega"
                        : "Entregar"}
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
  
          {/* Subtotales y Totales*/}
          <div className="order-totals">
            <div>
              <span>Subtotal</span>
              <strong>${subtotal.toFixed(2)}</strong>
            </div>

            <div>
              <span>Descuento</span>
              <strong
                className={(order?.discount ?? 0) > 0 ? "order-totals__discount" : ""}
              >
                {(order?.discount ?? 0) > 0 ? "-" : ""}
                ${(order?.discount ?? 0).toFixed(2)}
              </strong>
            </div>

            <div className="order-totals__total">
              <span>Total</span>
              <strong>${total.toFixed(2)}</strong>
            </div>
          </div>
        </section>

        {/* ENVIAR A COCINA / RECUPERAR DESPACHO */}
        {order && order.id === id &&
          (
            sendingToKitchen ||
            hasUnresolvedDispatch ||
            (!orderLocked && hasPendingItems)
          ) && (
            <div className="order-kitchen-action">
              <button
                type="button"
                className="btn btn-kitchen order-primary-action"
                onClick={() => { void sendToKitchen() }}
                disabled={sendingToKitchen || cancelling || (!hasUnresolvedDispatch && cancellationBlocksOrder)}
                aria-busy={sendingToKitchen}
              >
                {sendingToKitchen
                  ? "Enviando..."
                  : hasUnresolvedDispatch
                    ? "Verificar despacho"
                    : "Enviar a cocina"}
              </button>

              {hasUnresolvedDispatch && !sendingToKitchen && (
                <p role="status">
                  Hay un despacho sin confirmar. Verifica su resultado
                  antes de iniciar otro envío.
                </p>
              )}
            </div>
        )}

        {/* Descuentos */}
        {order && order.status !== OrderStatus.DRAFT && (
          <section className="order-section">
            <div className="order-section__header">
              <h2>Descuento</h2>
            </div>
            <div className="discount-controls">
              <select
                value={discountType}
                onChange={e =>
                  setDiscountType(
                    e.target.value as
                      "amount" | "percent"
                  )
                }
              >
                <option value="amount">
                  Monto
                </option>
                <option value="percent">
                  %
                </option>
              </select>

              <input
                type="text"
                inputMode="decimal"
                placeholder="Monto descuento"
                value={discount}
                onChange={e =>
                  setDiscount(e.target.value)
                }
                disabled={orderLocked}
              />

              <button
                className="btn btn-primary"
                onClick={applyDiscount}
                disabled={orderLocked}
              >
                Aplicar descuento
              </button>

              {(order.discount ?? 0) > 0 && (
                <button
                  className="btn btn-secondary"
                  onClick={removeDiscount}
                  disabled={orderLocked}
                >
                  Quitar descuento
                </button>
              )}
            </div>
          </section>
        )}

        {/* PAGOS */}
        <section className="order-section">
          {order && (
            <>
              <h2>Pagos</h2>
              {payments.length === 0 && ( <p>No hay pagos registrados</p>)}

              <div className="payment-list">
                {payments.map(payment => (
                  <div
                    key={payment.id}
                    className="payment-row"
                  >
                    <span>
                      ${payment.amount.toFixed(2)}
                      {" — "}
                      {paymentMethodLabel(
                        payment.method
                      )}
                    </span>

                    {status !== OrderStatus.CLOSED && (
                      <button
                        type="button"
                        className="btn btn-icon btn-danger"
                        title="Cancelar pago"
                        disabled={orderLocked}
                        onClick={() =>
                          cancelPayment(payment.id)
                        }
                      >
                        ×
                      </button>
                    )}
                  </div>
                ))}
              </div>

              <div className="payment-summary">
                <div>
                  <span>Total pagado</span>
                  <strong>
                    ${total_paid.toFixed(2)}
                  </strong>
                </div>

                <div>
                  <span>Saldo pendiente</span>
                  <strong>
                    ${remaining.toFixed(2)}
                  </strong>
                </div>
              </div>
            </>
          )}
        
          {/* FORMULARIO DE PAGO */}
          {order &&
            order.status !== OrderStatus.CLOSED && (
              <div className="payment-form">
                <h3>Registrar pago</h3>

                <input
                  type="number"
                  step="0.01"
                  min="0"
                  placeholder="Monto"
                  value={paymentAmount}
                  disabled={orderLocked}
                  onChange={e => setPaymentAmount(e.target.value)}
                />

                <div className="payment-methods">
                  <button
                    className="btn btn-payment-cash"
                    disabled={orderLocked}
                    onClick={() => registerPayment(PaymentMethod.CASH)}
                  >
                    💵 Efectivo
                  </button>

                  <button
                    className="btn btn-payment-card"
                    disabled={orderLocked}
                    onClick={() => registerPayment(PaymentMethod.CARD)}
                  >
                    💳 Tarjeta
                  </button>

                  <button
                    className="btn btn-payment-transfer"
                    disabled={orderLocked}
                    onClick={() => registerPayment(PaymentMethod.TRANSFER)}
                  >
                    🏦 Transferencia
                  </button>

                  <button
                    className="btn btn-payment-other"
                    disabled={orderLocked}
                    onClick={() => registerPayment(PaymentMethod.OTHER)}
                  >
                    🤝 Otro
                  </button>
                </div>
              </div>
          )}
        </section>

        {/* CANCELAR ORDEN */}
        {canCancelOrders && order && !orderLocked && (
            <button
              className="btn btn-danger"
              onClick={openOrderCancellation}
            >
              Cancelar orden
            </button>
        )}


        {/* CERRAR ORDEN SOLO SI CUMPLE REGLAS */}
        {canClose && (
          <div className="order-close-ready">
            <div>
              <strong>✓ Orden lista para cerrar</strong>
              <span>
                Todos los ítems fueron entregados
                y el saldo está pago.
              </span>
            </div>
            <button
              type="button"
              className="btn btn-success"
              onClick={closeOrder}
            >
              Cerrar orden
            </button>
          </div>
        )}
      </main>

      {/* AGREGAR PRODUCTOS */}
      <aside className="order-detail-sidebar">
        <section className="product-picker">
          <div className="product-picker__header">
            <h2>Agregar productos</h2>
          </div>

          {categories.map(category => (
            <div key={category.id} className="product-category-block">
              <button
                type="button"
                className="product-category"
                disabled={orderLocked}
                onClick={() => setOpenCategory(openCategory === category.id ? null : category.id)}
              >
                <span>
                  {category.name}
                </span>

                <span>
                  {openCategory === category.id
                    ? "−"
                    : "+"}
                </span>
              </button>

              {openCategory === category.id && (
                <div className="product-picker__items">
                  {category.products.map(product => (
                    <div
                      key={product.id}
                      className="product-picker__item"
                    >
                      <button
                        className="btn btn-product"
                        disabled={orderLocked}
                        onClick={() =>
                          addProduct(product.id)
                        }
                      >
                        <span>
                          {product.name}
                        </span>

                        <strong>
                          ${product.price.toFixed(2)}
                        </strong>
                      </button>

                      <button
                        className="btn btn-icon"
                        disabled={orderLocked}
                        onClick={() => setQuantities(current => ({...current,
                            [product.id]:
                              Math.max((current[product.id] || 1) - 1, 1)
                          }))
                        }
                      >
                        −
                      </button>

                      <strong className="product-picker__quantity">
                        {quantities[product.id] || 1}
                      </strong>

                      <button
                        className="btn btn-icon"
                        disabled={orderLocked}
                        onClick={() =>
                          setQuantities(current => ({
                            ...current,

                            [product.id]:
                              (current[product.id] || 1) + 1
                          }))
                        }
                      >
                        +
                      </button>

                      <button
                        type="button"
                        className="product-note-toggle"
                        disabled={orderLocked}
                        onClick={() =>
                          setOpenNotes(current => ({
                            ...current,
                            [product.id]: !current[product.id]
                          }))
                        }
                      >
                        {openNotes[product.id]
                          ? "− Ocultar nota"
                          : "+ Nota"}
                      </button>

                      {openNotes[product.id] && (
                        <textarea
                          className="product-notes"
                          disabled={orderLocked}
                          value={notes[product.id] || ""}
                          onChange={event =>
                            setNotes(current => ({
                              ...current,
                              [product.id]: event.target.value
                            }))
                          }
                          placeholder="Ej.: sin mayonesa, sin cebolla..."
                          maxLength={500}
                          rows={2}
                        />
                      )}


                    </div>
                  ))}
                </div>
              )}
            </div>

          ))}
        </section>
      </aside>
      
      {/* Modal para cancelación de items y de ordenes */}
      {cancellationTarget && (
        <div className="modal-backdrop">
          <div className="modal-card">

            <h2>
              {cancellationTarget.type === "item"
                ? "Cancelar item"
                : "Cancelar orden"}
            </h2>

            {cancellationTarget.type === "item" ? (
              <>
                <p>
                  Se cancelará{" "}
                  <strong>
                    {cancellationTarget.productName}
                  </strong>
                  . El item permanecerá registrado en el
                  historial de la orden.
                </p>

                {cancellationTarget.cancelsOrder && (
                  <p className="cancellation-warning">
                    Este es el último item activo. Al cancelarlo,
                    la orden también será cancelada.
                  </p>
                )}
              </>
            ) : (
              <p>
                Se cancelará la orden completa.
                Los items permanecerán registrados
                para conservar el historial.
              </p>
            )}

            <div className="modal-fields">
              <label>
                Motivo de cancelación

                <textarea
                  value={cancellationReason}
                  disabled={cancelling}
                  onChange={event =>
                    setCancellationReason(
                      event.target.value
                    )
                  }
                  maxLength={500}
                  rows={4}
                  autoFocus
                  placeholder={
                    cancellationTarget.type === "item"
                      ? "Ej.: plato frío, pedido incorrecto..."
                      : "Ej.: cliente canceló el pedido..."
                  }
                />
              </label>
            </div>

            <div className="modal-actions">
              <button
                className="btn btn-secondary"
                onClick={closeCancellationModal}
                disabled={cancelling}
              >
                Volver
              </button>

              <button
                className="btn btn-danger"
                onClick={() => { void confirmCancellation() }}
                disabled={
                  cancelling || cancellationBlocksOrder || sendingToKitchen || delivering ||
                  !cancellationReason.trim()
                }
              >
                {cancelling
                  ? "Cancelando..."
                  : cancellationTarget.type === "item"
                    ? "Cancelar item"
                    : "Cancelar orden"}
              </button>
            </div>

          </div>
        </div>
      )}



  </div>      
  )

}
