# Integrar SQLGuardLLM en una biblioteca

Instala el paquete base con `pip install --pre sqlguardllm`. Crea un guard con una política controlada por la aplicación y aplícalo antes de ejecutar el SQL.

```python
from sqlguardllm import Guard, Policy

guard = Guard(Policy(dialect="postgres", tables={"invoices"}, max_rows=100))

def execute_generated_sql(connection, generated_sql, trusted_context):
    approved_sql = guard.enforce(generated_sql, context=trusted_context)
    with connection.cursor() as cursor:
        cursor.execute(approved_sql)
        return cursor.fetchall()
```

Usa una cuenta de base de datos de solo lectura y proporciona el contexto desde la sesión autenticada. Si la validación rechaza la consulta o lanza un error, detén la ejecución. Nunca ejecutes el SQL original como alternativa. Configura las restricciones de columnas y filas que necesite la aplicación.

Usa `Guard.check()` y su `CheckResult` cuando necesites una decisión estructurada y códigos de infracción. La versión actual es alfa. Fija la versión en una prueba de integración y comprueba sus dependencias publicadas antes de compartir entorno con otra biblioteca que use SQLGlot.
