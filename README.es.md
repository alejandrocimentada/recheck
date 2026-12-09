[English](README.md) · Español

# Recheck

**Cada veredicto muestra cómo se obtuvo.**

Recheck revisa la carpeta de un artículo (artículo, datos, material suplementario, código), recalcula lo que puede a
partir de los propios archivos de los autores y redacta un informe de revisión (dossier) en el que cada hallazgo cita
una página, una cita textual, una tabla, un archivo o una columna.

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![Licencia: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

[Inicio rápido](#inicio-rápido) · [Qué se obtiene](#qué-se-obtiene) · [Cómo funciona](#cómo-funciona) · [Cómo lo medimos](#cómo-lo-medimos) · [Documentación](docs/how-recheck-works.md)

## Qué hace

| Paso | Qué ocurre |
|---|---|
| **Lee** | El PDF página por página, cada archivo de datos (CSV, Excel, R, SAS, Stata, Parquet...), el material suplementario y el código; los datos públicos que cita el artículo se descargan de repositorios incluidos en una lista de permitidos |
| **Extrae afirmaciones** | Las afirmaciones principales como hallazgos atómicos; el código comprueba que cada cita aparezca literalmente en el artículo |
| **Recalcula** | Los scripts escritos por el modelo se ejecutan en un proceso aparte sobre una copia de los datos; los resultados se comparan con el artículo teniendo en cuenta el redondeo |
| **Juzga** | Reglas fijas en el código, nunca el modelo; Contradicted (contradicha) requiere un segundo recálculo independiente que confirme la discrepancia |
| **Informa** | Un dossier de 7 secciones por artículo, más un resumen de la colección para una carpeta de artículos |

## Inicio rápido

1. **Instalar** (Windows, macOS o Linux; desde la carpeta de Recheck, idealmente en un entorno virtual):
   ```bash
   python -m venv .venv
   source .venv/bin/activate        # Windows: .venv\Scripts\activate
   pip install -e .
   ```
2. **Añadir la clave:** copiar `.env.example` a `.env` y poner la clave de la API de Anthropic después de `ANTHROPIC_API_KEY=`.
   ```bash
   cp .env.example .env             # Windows: copy .env.example .env
   ```
3. **Ejecutar:**
   ```bash
   recheck run <paper_folder> --out <output_folder> --progress
   ```

`<paper_folder>` es un artículo o una carpeta de carpetas de artículos (en ese caso también se escribe `collection_summary.md`):

```
my_paper/
  paper.pdf
  README.md
  data/          (opcional)
  supplements/   (opcional)
```

Ejemplo: `recheck run papers/02_Cohen_2018_CancerSEEK --out outputs/cancerseek --progress`

## Qué se obtiene

Una carpeta por artículo en `<output_folder>`:
- `dossier.md`: la revisión en 7 secciones: 1 Resumen, 2 Afirmaciones principales, 3 Verificación de la evidencia
  (Verified (verificada) / Contradicted / Cannot be assessed (no se puede evaluar), con el nivel de evidencia),
  4 Verificación de datos y código, 5 Omisiones en el informe e información faltante, 6 Preguntas para los autores,
  7 Recomendación (Accept / Minor / Major revision / Reject, es decir, aceptar, revisión menor, revisión mayor o
  rechazar, con la regla aplicada).
- `dossier.json`: el mismo contenido completo; `records.json`: cada resultado intermedio; `ledger.json`: cada
  llamada al modelo con tokens, tiempo y costo.

## Cómo funciona

```
ingest -> claims -> claim-to-evidence plan -> checks -> recompute (+ authors' code) -> inference & figures
       -> number guard -> verdicts (rules) -> dossier
```

El modelo extrae las afirmaciones, planifica los recálculos y escribe los scripts; el código comprueba cada cita,
ejecuta los scripts, verifica que cada recálculo corresponda a la población del artículo, elimina cualquier número
escrito por el modelo cuyo origen no pueda rastrear y aplica las reglas de decisión. Detalles (en inglés):
[docs/how-recheck-works.md](docs/how-recheck-works.md) (flujo de trabajo, reglas de decisión, evaluación) y
[docs/settings.md](docs/settings.md) (variables de entorno, proveedores).

## Cómo lo medimos

Durante el desarrollo de Recheck usamos los cinco artículos del concurso como conjunto de prueba. Antes de la primera ejecución, un agente de IA los leyó y anotó 20 afirmaciones principales, cada una con el veredicto que esperaba (`tests/expected.json`). Yo resolví los casos dudosos. Después de cada cambio en el sistema, lo volvimos a ejecutar sobre los mismos cinco artículos y comparamos su resultado con esa referencia mediante cuatro indicadores (`python tests/eval.py <run>`):

| Indicador | Qué mide | Valor final |
|---|---|---|
| Afirmaciones encontradas | Cuántas de las 20 afirmaciones de referencia extrajo Recheck | 18 de 20 |
| Acuerdo estricto | Entre las afirmaciones encontradas con una etiqueta esperada inequívoca, cuántas recibieron exactamente esa etiqueta | 10 de 10 |
| Valores recalculados | Números recalculados a partir de los datos y comparados con el artículo | 32 coinciden, 11 no comparables, 0 no coinciden |
| Contradicted falsos | Veredictos que acusaron injustamente a un artículo | 0 |

Como la referencia la escribió otra IA, estos indicadores son una comprobación de consistencia, no una verdad establecida (ground truth).

**Tiempo y costo de ejecución.** Ejecuciones reales con la API usando Claude Sonnet 5.5 (`claude-sonnet-5-5`; registrado por la pasarela como `anthropic/claude-sonnet-5.5`) en todos los pasos, enviadas a través de ZenMux, una pasarela compatible con Anthropic, con el mismo código y la misma configuración que el proveedor predeterminado (según el `ledger.json` de cada ejecución):
- **CancerSEEK (Cohen 2018):** 83.5 s · 6 llamadas al modelo · $0.31 (lectura de figuras omitida por el límite de gasto de prueba)
- **Meigs (2008):** 87.6 s · 8 llamadas al modelo · $0.31 (completa)
- **Strittmatter (1993):** parcial; el límite de gasto de prueba omitió dos pasos, por lo que no se presenta como una medición.
- **Por colección:** por defecto, los artículos se revisan de uno en uno, así que el tiempo y el costo se suman por artículo: las dos ejecuciones anteriores juntas tardaron 171.1 s y costaron $0.62.

El límite de gasto (`AUDITOR_SPEND_CAP_USD`) está desactivado por defecto; se fijó en $1.50 solo para estas ejecuciones de prueba.

**Qué salió mal en el camino.** Dos acusaciones falsas que detectamos y corregimos durante el desarrollo están documentadas en [docs/failure-case.md](docs/failure-case.md).

## Limitaciones

Estos son los principales límites que conviene tener en cuenta:
- Recheck verifica lo que la carpeta permite verificar: las afirmaciones de artículos sin datos suelen terminar como Cannot be assessed.
- El mismo artículo puede dar resultados distintos en ejecuciones repetidas, porque las respuestas del modelo varían.
- Los scripts escritos por el modelo se ejecutan en un proceso aparte con un límite de tiempo, no en un entorno aislado de seguridad (sandbox). Conviene ejecutar Recheck solo sobre carpetas de confianza.
- Los datos citados solo se descargan de repositorios públicos que permiten la descarga automatizada; los datos de acceso controlado se enumeran, pero no se descargan.
- Las figuras se leen visualmente y dan valores aproximados; nunca producen un veredicto Contradicted.

Más detalles (en inglés): [docs/how-recheck-works.md](docs/how-recheck-works.md#10-limitations-in-full).

## Créditos

Creado para el AI Robotix Hackathon (diciembre de 2026) con Claude Code.
- **Métodos reimplementados (sin copiar código):** statcheck (Nuijten et al., 2016) y GRIM (Brown & Heathers, 2016).
- **Ideas en las que nos basamos (sin copiar código):** [SciRepro](https://github.com/SajalDasShovon/SciRepro), [ScienceAI](https://github.com/eliaswestonfarber/scienceai) y [FactReview](https://github.com/DEFENSE-SEU/FactReview).

## Licencia

[MIT](LICENSE) © 2026 Alejandro Cimentada
