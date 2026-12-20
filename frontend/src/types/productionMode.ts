export type ProductionMode = "DIGITAL" | "TRADITIONAL" | "HYBRID"

export function productionModeLabel(mode: ProductionMode): string {
  switch (mode) {
    case "DIGITAL": return "Pantalla"
    case "TRADITIONAL": return "Solo comanda"
    case "HYBRID": return "Pantalla + comanda"
  }
}
