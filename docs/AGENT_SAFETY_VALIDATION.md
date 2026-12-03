# Agent safety validation / Validación de seguridad para agentes

Use this index to find the regression tests, engine checks and runnable
examples for the features tracked by [issue #165](https://github.com/jmmana/sqlguardllm/issues/165).
The [CI workflow](https://github.com/jmmana/sqlguardllm/actions/workflows/ci.yml)
runs the core regression tests. The [Engines workflow](https://github.com/jmmana/sqlguardllm/actions/workflows/engines.yml)
provides live database and upstream coverage where applicable.

Usa este índice para localizar las pruebas de regresión, las comprobaciones
con motores y los ejemplos ejecutables de la épica #165. CI ejecuta las
pruebas de regresión y Engines aporta cobertura con bases de datos y
servidores MCP reales donde corresponde.

| Feature / Función | Regression coverage / Regresión | Engine coverage / Motores | Runnable example / Ejemplo |
| --- | --- | --- | --- |
| Controlled writes / Escrituras controladas | [Write policy cases](https://github.com/jmmana/sqlguardllm/blob/main/tests/corpus/writes.yaml) | [Approval, execution and undo](https://github.com/jmmana/sqlguardllm/blob/main/tests/engines/test_write_runtime_engines.py) | [Write guide and undo demo](WRITES.md) |
| Tainted MCP sessions / Sesiones MCP contaminadas | [Session cases](https://github.com/jmmana/sqlguardllm/blob/main/tests/test_taint.py), [HTTP isolation](https://github.com/jmmana/sqlguardllm/blob/main/tests/test_taint_http.py) | [PostgreSQL session isolation](https://github.com/jmmana/sqlguardllm/blob/main/tests/engines/test_taint_engines.py) | [Session demo](https://github.com/jmmana/sqlguardllm/blob/main/examples/taint_demo.py) |
| MCP proxy / Proxy MCP | [Tool filtering and policy refusals](https://github.com/jmmana/sqlguardllm/blob/main/tests/test_proxy.py), [transport and passthrough checks](https://github.com/jmmana/sqlguardllm/blob/main/tests/test_proxy_hardening.py) | [Real upstreams](https://github.com/jmmana/sqlguardllm/blob/main/tests/engines/test_proxy_upstreams.py) | [Proxy examples](PROXY.md#examples) · [Ejemplos del proxy](es/PROXY.md) |
| Allowed procedures / Procedimientos permitidos | [Procedure policy cases](https://github.com/jmmana/sqlguardllm/blob/main/tests/corpus/procedures.yaml) | [PostgreSQL and SQL Server calls](https://github.com/jmmana/sqlguardllm/blob/main/tests/engines/test_procedures_engines.py) | [Local procedure demo](PROCEDURES.md#try-the-policy-locally) |
| Guard benchmark / Benchmark de validadores | [Corpus and adapter tests](https://github.com/jmmana/sqlguardllm/blob/main/tests/test_bench.py) | [Adapter and guarded read smoke test](https://github.com/jmmana/sqlguardllm/blob/main/tests/engines/test_engines.py) | [Runnable benchmark examples](BENCHMARK.md) |

Session and proxy regressions live in their runtime suites because they
depend on session state or tool transport. The benchmark validates corpus
integrity, classifications and adapter errors. The engine smoke test checks
that the built-in adapter accepts an ordinary read and rejects a write,
then executes the read under a row-filter policy and checks the returned rows.
Database execution stays outside the benchmark's measurements.

Las regresiones de sesiones y del proxy dependen del estado de la sesión
o del transporte MCP y se prueban en sus respectivas suites. El benchmark
valida la integridad del corpus, las clasificaciones y los errores de los
adaptadores. La prueba con motores verifica que el adaptador integrado acepte
una lectura y rechace una escritura. Después ejecuta la lectura con una
política de filtrado por fila y comprueba el resultado. La ejecución SQL
queda fuera de las métricas del benchmark.
