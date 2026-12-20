/**
 * Respuesta de estaciones (D1.2-B).
 */
export interface Station {
  id: number
  name: string
  active: boolean
  screen_enabled: boolean
  printer_enabled: boolean
  printer_id: number | null
}

export interface StationCreate {
  name: string
}

export interface StationUpdate {
  name: string
}
