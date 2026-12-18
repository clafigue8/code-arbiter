# code-arbiter

Evalúa, compara y **promueve** código generado por modelos (locales o de pago).
Está pensado para un flujo en el que un modelo local barato genera el código y un modelo
superior **solo revisa**, y solo cuando hace falta. Revisar cuesta menos que generar, y no
todo necesita revisión cara.

```
candidatos ──► 1. checks deterministas ──► 2. revisor barato ──► 3. auditor de pago ──► promover / rechazar
 (qwen, ds…)     tests, lint, tipos           OpenCode Go,          solo si hay dudas
                 COSTE 0                      Qwen local…           y hay presupuesto
```

## 📱 Versión web (celular)

**https://clafigue8.github.io/code-arbiter/**

Abre la página, configura tus modelos en **Ajustes**, pega la tarea y el código de cada candidato
y toca **Evaluar**. Las claves y el historial se guardan solo en tu navegador.
La versión web no ejecuta tests (el navegador no corre Python): solo hace la revisión con IA y el
escalamiento al auditor. Para los tests usa la CLI de abajo.

Algunos proveedores no permiten llamadas desde el navegador (CORS). OpenRouter y Anthropic sí.
Un modelo local (`localhost`) no es alcanzable desde el celular.

## Instalación (CLI)

```bash
git clone https://github.com/clafigue8/code-arbiter && cd code-arbiter
pip install -e .          # sin dependencias externas (Python ≥ 3.11)
arbiter init              # crea arbiter.toml a partir del ejemplo
```

En `arbiter.toml` defines los proveedores (cualquier API compatible con OpenAI: llama.cpp,
LM Studio, Ollama, vLLM, OpenCode, OpenRouter…), los roles `reviewers` y `auditor`, los checks
y el presupuesto mensual. Las claves van en variables de entorno, nunca en el archivo.

## Uso

```bash
arbiter eval -t tarea.md \
  --overlay mis_tests/ \
  qwen=./salida/qwen  deepseek=./salida/deepseek
```

- Cada candidato es una carpeta o un archivo, con el formato `etiqueta=ruta`.
- `-t` recibe un archivo con la tarea o el texto directamente.
- `--overlay` copia tus tests "ocultos" encima de cada candidato. Así el modelo no puede
  hacer trampa reescribiendo los tests, y el revisor LLM tampoco los ve.
- El ganador se copia a `promoted/<run>-<etiqueta>/` junto con `ARBITER_REPORT.md`.

Opciones útiles:

| flag | efecto |
|---|---|
| `--no-review` | solo checks, sin gastar tokens |
| `--audit always` / `never` | fuerza o prohíbe la llamada al auditor |
| `--no-promote` | solo evaluar |
| `-q` | una línea de salida: `DECISIÓN ganador $coste informe.md` |

Para ver lo gastado en el mes y su desglose por proveedor: `arbiter budget`.

### Código de salida (para integrarlo en tu harness u orquestador)

| exit | decisión | qué hacer |
|---|---|---|
| 0 | `PROMOTED` | mergear el ganador |
| 1 | `REJECTED` | regenerar (todos fallaron o el auditor rechazó) |
| 2 | `ESCALATION_NEEDED` | hacía falta el auditor y no se pudo llamar (sin presupuesto o sin auditor): decide tú |

## Cómo decide

1. **Checks** (`[[checks]]`): cada comando se ejecuta en una copia aislada del candidato. Si
   falla un check con `required = true`, el candidato queda **descalificado** antes de gastar un
   solo token.
2. **Revisor**: puntúa de 0 a 10 la corrección (que pesa doble), el ajuste a la tarea, la
   arquitectura, la mantenibilidad y la seguridad, y anota los problemas críticos. Si
   configuras varios revisores, se promedian.
3. **Puntaje final** = `static_weight·checks + review_weight·revisor`.
4. **Se escala al auditor** cuando ocurre cualquiera de estas cosas:
   - el mejor puntaje queda bajo `promote_threshold`;
   - los dos mejores están separados por menos de `tie_margin`;
   - el revisor marcó problemas críticos;
   - los revisores discrepan en 2,5 puntos o más;
   - ningún revisor respondió con algo válido.
5. **Auditor**: ve todos los candidatos viables, los checks y la opinión del revisor. Elige un
   ganador o ninguno, y lista los arreglos necesarios y en qué se equivocó el revisor barato.
   Antes de llamarlo se estima el coste y se compara con lo que queda del presupuesto del mes.

Cada llamada queda registrada en `.arbiter/ledger.jsonl` con sus tokens y su coste.
Cada ejecución deja `report.md` y `result.json` en `.arbiter/runs/<run_id>/`.

## Ejemplo incluido (sin LLM, coste 0)

```bash
cd examples
arbiter -c arbiter.toml eval -t task.md --overlay hidden_tests \
  qwen-local=candidates/qwen-local deepseek-go=candidates/deepseek-go
```

`deepseek-go` queda descalificado porque no valida entradas inválidas, y `qwen-local` se promueve.

## Seguridad

Los checks **ejecutan el código de los candidatos** en tu máquina. Si el código viene de un
modelo y no lo has revisado, corre `arbiter` dentro de un contenedor o una VM.

## Tests

```bash
pip install -e '.[dev]' && pytest
```
