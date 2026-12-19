// -------------------------------------------------------
// Generar UUID v4 compatible también con redes LAN HTTP.
// -------------------------------------------------------

export function createOperationId(): string {

    if (!globalThis.crypto?.getRandomValues) {

        throw new Error(
            "No se puede generar un identificador seguro"
        )
    }

    const bytes = new Uint8Array(16)

    globalThis.crypto.getRandomValues(bytes)

    // Versión 4

    bytes[6] = (bytes[6] & 0x0f) | 0x40

    // Variante RFC

    bytes[8] = (bytes[8] & 0x3f) | 0x80

    const hex = Array.from(
        bytes,
        byte => byte.toString(16).padStart(2, "0")
    ).join("")

    return [
        hex.slice(0, 8),
        hex.slice(8, 12),
        hex.slice(12, 16),
        hex.slice(16, 20),
        hex.slice(20, 32),
    ].join("-")
}