# Política de estabilidad (1.x)

Desde la 1.0.0, sqlguardllm sigue el [Versionado Semántico](https://semver.org/lang/es/). Esta página dice exactamente qué promete. [English](../STABILITY.md).

En corto: la API del guard, los códigos de infracción, el esquema del archivo de política, los comandos de la CLI y el protocolo HTTP v1 no se rompen antes de la 2.0. Lo marcado como experimental y el texto de los mensajes pueden cambiar en una versión menor.

## Qué es estable en 1.x

Dentro de 1.x nada de lo siguiente se elimina, se renombra ni cambia de forma que el código o las políticas existentes correctas dejen de funcionar.

| Superficie | Qué cubre |
|---|---|
| API de Python | Cada nombre de `sqlguardllm.__all__` que lista [api.md](../api.md) y sus miembros documentados: `Guard` (`check`, `enforce`, `explain`, `wrap`), `Policy` (campos, `from_dict`, `from_file`), `CheckResult`, `Violation`, `ViolationCode`, `Explanation`, `GuardViolation`, `PolicyError`, `PolicySet`, `FunctionPolicy`, `AuditLog`, `AuditEvent`, `__version__`. Los parámetros y campos conservan nombre, tipo y significado. |
| Decisiones | `CheckResult.ok`, `codes` y `tables` para un SQL, política y contexto dados no cambian de forma que acepte más, salvo por las reglas de seguridad de abajo. El `sql` reescrito sigue cumpliendo la política; su texto exacto no se promete (el formato del SQL generado puede cambiar). |
| Códigos de infracción | Los códigos estables (abajo). |
| Esquema de la política | Las claves, tipos y significado de `schema/policy.schema.json` (lo que imprime `sqlguardllm schema`), en YAML y JSON. Una política de 1.0 carga y significa lo mismo en cada versión 1.x. Las claves nuevas son opcionales. |
| CLI | `sqlguardllm check`, `test`, `lint` y `schema`: nombres, opciones, formatos de entrada y códigos de salida. Se pueden añadir opciones y códigos de advertencia del linter. |
| Servidor HTTP | Protocolo v1 bajo `/v1`, documentado en [SERVER.md](../SERVER.md) y [PROTOCOL.md](../PROTOCOL.md) (protocolo stdio del motor, `hello.protocol` = 1). Los cambios dentro de v1 solo añaden; los clientes deben ignorar campos desconocidos. Todo lo demás exige `/v2` y una versión mayor. |
| Clientes Node.js y .NET | La API pública de `sqlguardllm` en npm y de `SqlGuardLlm` en NuGet que refleja lo anterior: check, enforce, explain y wrap de `SqlGuard`/`ISqlGuard`, opciones, `CheckResult`, `Violation`, `GuardViolation`. Los paquetes comparten versión (ver [paquetes](packages.md)). La [suite de conformidad](../CONFORMANCE.md) mantiene su comportamiento igual al de Python. |

### Códigos de infracción estables

`parse_error`, `empty_statement`, `multiple_statements`, `not_a_query`, `write_operation`, `row_lock`, `table_not_allowed`, `hidden_column`, `denied_function`, `missing_context`, `invalid_context`, `too_complex`, `missing_required_filter`, `aggregate_required`, `audit_failure`.

Los códigos son cadenas. Son la parte del resultado sobre la que puedes ramificar. El conjunto lo fija `tests/test_public_api.py`.

## Qué no está cubierto

Esto puede cambiar, o eliminarse, en cualquier versión menor. Cada elemento lleva en su docstring y en [api.md](../api.md) la misma nota:

> Experimental: not covered by the 1.x stability guarantee (see [STABILITY.md](../STABILITY.md)); it may change in a minor release.

- `Policy.from_database` y el extra `sqlguardllm[db]`.
- El modo proxy (`sqlguardllm proxy`).
- El middleware de FastMCP, `sqlguardllm.fastmcp` ([FASTMCP.md](FASTMCP.md)).
- `sqlguardllm doctor` y el módulo `sqlguardllm.doctor`.
- Políticas iniciales para ERP: `sqlguardllm init`, el módulo `sqlguardllm.erp` y el contenido de cada plantilla ([ERP.md](ERP.md)). El archivo de política que escribe es una política normal.
- Escrituras controladas: `Policy.writes`, `WritePolicy`, `TableWrites`, `Guard.check_write`, `WriteCheckResult` y los códigos `write_not_allowed`, `write_column_not_allowed`, `missing_where`, `too_many_rows`.
- Procedimientos almacenados: `Policy.procedures` y los códigos `procedure_not_allowed`, `procedure_param_invalid`.
- Sesiones contaminadas: `untrusted_columns`, `sensitive_tables`, `on_tainted` y el código `tainted_session`.
- Consultas verificadas (`sqlguardllm.catalog`, `sqlguardllm mcp --catalog`, las herramientas `list_verified_queries` y `run_verified_query`, `sqlguardllm catalog check`, los campos de auditoría `catalog_query` y `catalog_version`, [CATALOG.md](CATALOG.md)).
- Comprobaciones de plan (`sqlguardllm.plan`, `PlanGuard`, `sqlguardllm mcp --plan-full-scan` y `--plan-on-exceed`, [PLAN_CHECKS.md](PLAN_CHECKS.md)).
- Comparar políticas (`sqlguardllm.policy_diff`, `sqlguardllm diff`, [POLICY_DIFF.md](POLICY_DIFF.md)).
- Clases de datos sensibles: `Policy.data_classes`, `Policy.column_classes`, `Policy.not_sensitive`, `Explanation.data_classes`, `sqlguardllm.classes` y `sqlguardllm classify` ([CLASSES.md](CLASSES.md)).
- Revisión de literales: `Policy.literal_check` y el código `sensitive_literal` ([CLASSES.md](CLASSES.md#literales-en-una-consulta-literal_check)).
- Consejos sobre consultas: `Policy.advice`, `Explanation.advice`, `sqlguardllm.advice`, `sqlguardllm check --advice` y el código `low_query_score` ([ADVICE.md](ADVICE.md)).
- Modo sombra (`sqlguardllm.shadow`, `ShadowGuard`, `sqlguardllm shadow`, [SHADOW.md](SHADOW.md)).
- El red team (`sqlguardllm.redteam`, `sqlguardllm redteam`, [REDTEAM.md](REDTEAM.md)).
- Servidor MCP: la herramienta `query` básica es estable; las herramientas adicionales y los campos extra de los resultados no.
- El banco de pruebas (`sqlguardllm.bench`, `benchmarks/`) y el código de demos, playground e investigación.
- Redacción: `Violation.message`, el texto de `Explanation` y los catálogos en inglés y español. Usa `code`, nunca el texto, para la lógica.
- Formatos de log: el registro de auditoría y las líneas de log del servidor. A los campos de evento documentados en [AUDIT.md](../AUDIT.md) solo se les añade.
- Todo lo que empiece con guion bajo o esté en un módulo que `sqlguardllm` no exporta.

Los códigos de las funciones experimentales conservan su grafía, pero cuándo y cómo se producen forma parte del experimento. Cuando una función sale de la lista de experimentales, es una versión menor con entrada en el changelog y desde entonces queda cubierta.

## Reglas de SemVer {#semver}

| Cambio | Versión |
|---|---|
| Eliminar o renombrar un nombre, campo, opción, clave de política, campo de protocolo o código estable; cambiar una firma de forma incompatible; cambiar el comportamiento documentado | mayor |
| Añadir una API, opción, clave opcional de política, opción de CLI, campo de respuesta o código de infracción; promover una función experimental; ampliar el rango de sqlglot | menor |
| Corrección de errores, rendimiento, documentación, una corrección de seguridad (abajo) | parche |
| Cambiar algo experimental | menor (o parche) |

Python usa la grafía PEP 440 y npm/NuGet la de SemVer para los preliminares; los tres paquetes publican siempre la misma versión.

## Política de obsolescencia

Una API estable se marca como obsoleta antes de eliminarse. Una API obsoleta sigue funcionando y emite una advertencia (`DeprecationWarning` en Python, el equivalente en los demás clientes) durante al menos una versión menor completa, aparece en el changelog en "Deprecated" con su reemplazo y solo se elimina en la siguiente versión mayor. Marcar como obsoleta nunca cambia el comportamiento.

## Códigos de infracción nuevos

Añadir un código es una versión menor: una regla nueva puede rechazar SQL con un motivo nuevo. Quien consume los resultados debe tratar un código desconocido como un rechazo (el guard falla cerrado) y mostrar su mensaje. Renombrar o eliminar un código estable es una versión mayor. Una consulta rechazada sigue rechazándose con el mismo código, aunque `violations` pueda ganar códigos adicionales.

## Correcciones de seguridad {#security}

Un guard existe para rechazar SQL peligroso. Cuando se encuentra una evasión, la corrección hace al guard más estricto y se publica como **versión de parche aunque rechace SQL que antes se permitía**. Razón: el SQL que ahora se rechaza era un agujero, no una función, y retener una corrección de seguridad hasta una versión menor deja expuestos a los usuarios. La aplicamos de la forma más acotada posible, añadimos el caso al corpus adversarial y etiquetamos la entrada del changelog como `Security (stricter)` para que se vea qué parche cambió una decisión. Si la corrección necesita un código nuevo o cambia una clave de política, sigue siendo un parche cuando solo endurece, y los detalles van en el aviso ([SECURITY.md](https://github.com/jmmana/sqlguardllm/blob/main/SECURITY.md)). Una corrección que rechaza menos (un falso positivo) es un parche solo si no puede admitir nada que la política quería bloquear.

## Política de soporte de sqlglot {#sqlglot}

sqlglot es la única dependencia de ejecución y las diferencias de análisis importan para la seguridad, así que el rango está fijado en `pyproject.toml` y esta política describe cómo se mueve, no qué versiones contiene hoy.

- **Soportadas:** las versiones mayores de sqlglot dentro del rango declarado, una mayor a la vez salvo que una nota de versión diga otra cosa. Probamos los límites inferior y superior del rango.
- **Seguir las mayores nuevas:** empezamos a probar una versión mayor nueva de sqlglot poco después de su publicación y buscamos soportarla en una o dos versiones menores nuestras. No ampliamos el rango para una mayor de sqlglot que no haya pasado nuestras pruebas.
- **Qué debe pasar antes de subir:** el corpus adversarial completo, la [suite de conformidad](../CONFORMANCE.md) y las suites de fuzzing, sin nuevos resultados peligrosos aceptados ni cambios de decisión sin explicar. Las diferencias se revisan una por una.
- **Tipo de versión:** subir o ampliar el rango para una mayor nueva de sqlglot es una versión **menor** una vez que esas suites pasan. Dejar de soportar una mayor antigua también es menor, anunciado antes como obsolescencia.
- **Seguridad:** si un cambio de sqlglot abre una evasión, acotamos el rango o corregimos de nuestro lado en un parche, bajo la política de seguridad anterior.
- **Integración:** las bibliotecas que dependen de sqlguardllm deben aceptar el rango declarado y no fijar sqlglot más estrictamente. El rango actual está en `pyproject.toml`; ver [integrar](embedding.md) y [compatibilidad](../COMPATIBILITY.md).

## Cómo se hace cumplir

- `tests/test_public_api.py` compara `__all__`, las firmas de `Guard` y `Policy`, los campos de `CheckResult` y `Violation` y los códigos de infracción con `tests/data/public_api.json`. Un cambio deliberado regenera la instantánea (`SQLGUARD_UPDATE_API_SNAPSHOT=1 uv run pytest tests/test_public_api.py`) y se ve en la revisión.
- El esquema de la política, los protocolos HTTP y stdio y los clientes Node y .NET se mantienen con los mismos resultados mediante la [suite de conformidad](../CONFORMANCE.md).
