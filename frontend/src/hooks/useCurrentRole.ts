import { useEffect, useState } from "react"
import { readAuth } from "../services/auth"

type CurrentRole = ReturnType<typeof readAuth>["role"]

// Lee la sesión existente sólo para habilitar controles. El backend
// sigue siendo responsable de autorizar cada operación.
export function useCurrentRole(): CurrentRole {
  const [role, setRole] = useState<CurrentRole>(null)

  useEffect(() => {
    const refresh = () => { setRole(readAuth().role) }
    refresh()
    window.addEventListener("authChanged", refresh)
    window.addEventListener("storage", refresh)
    window.addEventListener("focus", refresh)

    return () => {
      window.removeEventListener("authChanged", refresh)
      window.removeEventListener("storage", refresh)
      window.removeEventListener("focus", refresh)
    }
  }, [])

  return role
}
