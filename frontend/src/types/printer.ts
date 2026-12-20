/**
 * Subconjunto de PrinterResponse requerido por el selector de estaciones.
 * La API devuelve además los datos de conexión y configuración de impresión.
 */
export interface PrinterSummary {
  id: number
  name: string
  active: boolean
}
