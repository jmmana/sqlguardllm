# Modo sombra

*English: [SHADOW.md](../SHADOW.md)*

> Experimental: no cubierto por la garantía de estabilidad 1.x (ver [STABILITY.md](../STABILITY.md)); puede cambiar en una versión menor.

Mide el impacto de una **política candidata** sobre tu carga real antes de desplegarla. El modo sombra está **desactivado por defecto**: nada cambia a menos que construyas un `ShadowGuard`.

```python
from sqlguardllm import Guard, Policy
from sqlguardllm.shadow import ShadowGuard

guard = ShadowGuard(Guard(politica_activa), candidate=politica_candidata)
filas = guard.wrap(ejecutar, context_fn)("SELECT ...")   # o guard.check(sql, context)
print(guard.report().to_dict())
```

## Qué garantiza

- **Solo decide el guard activo.** `check`, `enforce` y `wrap` devuelven exactamente lo que devuelve el `Guard` activo, y el SQL que se ejecuta es el reescrito por el guard activo. La candidata corre después de la decisión activa, nunca autoriza una consulta, nunca cambia el SQL y nunca dispara una segunda ejecución.
- **Los errores de la candidata se cuentan, no se lanzan.** Si falla, el reporte lo cuenta en `error` con el nombre de la clase de la excepción (nunca su mensaje). Un error del guard activo se propaga como siempre y no se registra nada.
- **El reporte no filtra datos.** Contiene contadores, códigos de violación estables, nombres de clase de excepción, huellas de política y huellas de la *forma* del SQL (sha256 del SQL con los literales cambiados por `?`). No tiene SQL, literales, valores de contexto, identidad, nombres de tablas o columnas ni texto de mensajes, así que no puede revelar nada que la política activa oculte. El callback opcional `on_event` recibe los mismos campos por consulta.

## El reporte

| Resultado | Significado |
|---|---|
| `would_allow` | la candidata permite la consulta (con el mismo SQL que ejecutaría el guard activo, o el guard activo la negó) |
| `would_rewrite` | ambas permiten, pero la candidata ejecutaría otro SQL (otro tope de filas, filtro o máscara) |
| `would_deny` | la candidata la niega; `candidate_codes` cuenta los códigos |
| `error` | no se pudo evaluar la candidata; `error_types` cuenta las clases de excepción |

`changes` compara con la decisión activa: `unchanged`, `rewritten`, `newly_denied` (el activo permite y la candidata niega: las que hay que revisar; `newly_denied_codes` dice por qué), `newly_allowed` y `error`. `shapes` lista las huellas de forma del SQL de cada cambio, para encontrar las consultas sin registrarlas nunca.

## Desde la línea de comandos

```bash
sqlguardllm shadow --policy activa.yaml --candidate candidata.yaml consultas.sql
sqlguardllm shadow --policy activa.yaml --candidate candidata.yaml trafico.jsonl --format json
```

`consultas.sql` lleva una sentencia por línea (se omiten las líneas vacías y las que empiezan con `--`); un archivo `.jsonl` lleva `{"sql": "...", "context": {...}}` por línea. `--context` da un contexto por defecto. La salida son solo conteos y códigos. Código de salida 0 si todo va bien y 2 en errores de uso o de política.

## Ejemplo ejecutable

[`examples/shadow_demo.py`](https://github.com/jmmana/sqlguardllm/blob/main/examples/shadow_demo.py) compara dos políticas con tráfico sintético sobre SQLite en memoria y muestra que solo se ejecutan las consultas que permite la política activa:

```bash
uv run python examples/shadow_demo.py
```

## Notas

- La candidata recibe el mismo contexto; construye su política como en producción (los filtros de fila necesitan las mismas claves de contexto, o aparecen como `missing_context`).
- Un `Guard` candidato con su propio `audit` sigue escribiendo eventos; pasa una `Policy` para una comparación silenciosa.
- La comparación duplica el tiempo de CPU del guard por consulta (el guard es local y rápido; no añade viajes a la base de datos).
