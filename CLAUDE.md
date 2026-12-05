# redcheck-harness

Harness agnóstico del agente para RedCheck (specs + contratos aplicados fuera del modelo, sprints diurnos y nocturnos). Ver `README.md` para el mapa y la hoja de ruta.

## Cómo trabajamos en este repo

- Es un proyecto **de aprendizaje**: se construye iterativamente y a mano con el usuario. Avanza una iteración de la hoja de ruta cada vez, explicando el porqué de cada pieza antes de escribirla. No adelantes iteraciones ni generes código de golpe.
- El núcleo es **Python 3.10+ solo con la librería estándar**. Nada de dependencias salvo acuerdo explícito (excepción prevista: el SDK del proveedor de modelo en la iteración 0).
- Lo específico de cada harness (Claude Code, Codex, OpenCode…) va en `adaptadores/`, nunca en el núcleo.
- La puerta falla cerrado: ante un error o algo ambiguo, deniega.
- El agente nunca puede aprobar ni ampliar sus propios contratos.
- Repo **público**: nada de secretos, datos reales ni rutas personales en el código.
