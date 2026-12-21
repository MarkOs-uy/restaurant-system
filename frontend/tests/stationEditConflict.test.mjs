import test from "node:test"
import assert from "node:assert/strict"
import { stationChangedSinceEdit } from "../src/utils/stationEditConflict.ts"

const original = { id: 1, name: "Cocina", active: true, screen_enabled: true, printer_enabled: false, printer_id: null }
test("creación no tiene conflicto de estación", () => assert.equal(stationChangedSinceEdit(null, []), false))
test("nueva respuesta con valores idénticos no invalida borrador", () => assert.equal(stationChangedSinceEdit(original, [{...original}]), false))
for (const [field, value] of Object.entries({name: "Bar", active:false, screen_enabled:false, printer_enabled:true, printer_id: 3})) {
  test("cambio remoto: "+field, () => assert.equal(stationChangedSinceEdit(original, [{...original, [field]:value}]), true))
}
test("estación ausente", () => assert.equal(stationChangedSinceEdit(original, []), true))
test("cambiar otra estación no invalida edición", () => assert.equal(stationChangedSinceEdit(original, [{...original}, {...original, id: 2, name:"Otra"}]), false))
