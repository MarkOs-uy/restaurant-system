/** Respuesta completa de la API de estaciones. */
export interface Station {
  id: number
  name: string
  active: boolean
  screen_enabled: boolean
  printer_enabled: boolean
  printer_id: number | null
}

/** El backend permite crear una estación digital omitiendo los canales. */
export interface StationCreate {
  name: string
  screen_enabled?: boolean
  printer_enabled?: boolean
  printer_id?: number | null
}

/** PATCH parcial. Sólo printer_id admite null para desasignar. */
export interface StationUpdate {
  name?: string
  screen_enabled?: boolean
  printer_enabled?: boolean
  printer_id?: number | null
}
