# redcheck-harness

Harness agnóstico del agente para RedCheck: **specs y contratos** que se hacen cumplir **fuera del modelo**, con **sprints diurnos y nocturnos**.

Este repo se construye paso a paso, a mano, para aprender cómo funciona un harness por dentro.

> Una **spec** dice qué se espera. Un **contrato** dice qué está autorizado a ocurrir, por quién, con qué límites y hasta cuándo.
> — idea tomada de [Yema](https://github.com/gonzalezpazmonica/yema)

---

## Qué es un harness

Un modelo (Claude, Gemini, GPT, un modelo local…) solo recibe texto y devuelve texto. **El harness es el programa que lo rodea y lo convierte en un agente.**

```
          ┌──────────────────── HARNESS ────────────────────┐
persona ─►│ 1. contexto: qué instrucciones y ficheros le das│
          │ 2. bucle:   modelo pide herramienta → la ejecuto│◄──► modelo
          │             → le devuelvo el resultado → repite │
          │ 3. control: qué se le permite hacer (permisos)  │
          │ 4. estado:  qué sobrevive entre sesiones        │
          └─────────────────────────────────────────────────┘
```

Claude Code, Codex u OpenCode son harnesses completos.

## Qué significa "agnóstico del agente" aquí

No reescribimos el bucle de cada herramienta. Escribimos una **capa propia** (specs, contratos, puerta, evidencia, sprints) y la enchufamos a cualquier harness mediante **adaptadores**:

```
            spec + contrato (aprobado por una persona)
                          │
                          ▼
   ┌──────────────── núcleo (Python stdlib) ────────────────┐
   │ validador · puerta (decide cada efecto) · evidencia     │
   └───────────────┬───────────────────┬────────────────────┘
                   │                   │
         adaptador Claude Code   adaptador Codex / OpenCode / …
```

El núcleo solo necesita que el harness le entregue cada intento de usar una herramienta (`tool_name`, `tool_input`, `cwd`) y aceptar un "sí" o un "no".

## Specs y contratos

- **Spec (SDD):** qué hay que construir y cómo se verifica.
- **Contrato:** propósito, ámbito (dónde puede escribir), efectos permitidos y prohibidos, órdenes exactas, presupuesto, caducidad y postcondiciones con evidencia.

El contrato no depende de la buena voluntad del modelo: lo aplica la **puerta**, código que está fuera del modelo y que falla cerrado.

## Sprints diurnos y nocturnos

El mismo mecanismo con distinta configuración:

| | Diurno | Nocturno |
|---|---|---|
| Persona | Presente, conversa y aprueba | Ausente; aprueba el contrato antes |
| Bucle | Sesión interactiva | Un agente nuevo por tarea, estado en ficheros |
| Riesgo | Hasta remoto, aprobando por efecto | Solo tareas seguras, ramas `agent/*`, PR en borrador, nada remoto |
| Límites | Flexibles | Caducidad por la mañana, presupuesto, máximo de fallos |
| Salida | El trabajo hecho | Informe de mañana con evidencia y decisiones pendientes |

## Hoja de ruta (iterativa)

- [ ] **0. Mini-bucle a mano** — ~100 líneas para ver qué es un harness: llamar al modelo, ejecutar herramientas, devolver resultados. Solo para aprender.
- [ ] **1. Formatos** — esquema de spec y de contrato, más un validador.
- [ ] **2. La puerta** — hook `PreToolUse` que aplica el contrato (adaptador Claude Code).
- [ ] **3. Evidencia** — registro de cada decisión de la puerta.
- [ ] **4. Sprint diurno** — aplicado a un cambio real en otro repo de RedCheck.
- [ ] **5. Sprint nocturno** — bucle sin estado en sesión, `state.json`, informe de mañana.
- [ ] **6. Segundo adaptador** — Codex u OpenCode, para demostrar que es agnóstico.

## Referencias

- [Savia](https://github.com/gonzalezpazmonica/savia): metaorquestadora; ver la skill `overnight-sprint` y la propuesta SE-226 (bucle sin estado en sesión).
- [Yema](https://github.com/gonzalezpazmonica/yema): harness de contratos con puerta fuera del modelo.
- [Gentleman Programming](https://github.com/Gentleman-Programming): `gentle-ai`, `agent-teams-lite` (SDD con subagentes), `engram` (memoria), ODD.

## Requisitos

Python 3.10+ sin dependencias externas (salvo el SDK del proveedor de modelo en la iteración 0).
