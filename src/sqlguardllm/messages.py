"""Human-readable violation messages in English and Spanish.

Messages never include values from the caller's context: only SQL fragments and names that
already appear in the query or the policy.
"""

from __future__ import annotations

from sqlguardllm.result import Violation, ViolationCode

LANGUAGES = ("en", "es")

_TEMPLATES: dict[ViolationCode, dict[str, str]] = {
    ViolationCode.PARSE_ERROR: {
        "en": "The SQL could not be understood, so it was rejected: {detail}",
        "es": "No se pudo entender el SQL, así que se rechazó: {detail}",
    },
    ViolationCode.EMPTY_STATEMENT: {
        "en": "There is no SQL statement to run",
        "es": "No hay ninguna sentencia SQL para ejecutar",
    },
    ViolationCode.MULTIPLE_STATEMENTS: {
        "en": "Only one statement is allowed, found {detail}",
        "es": "Solo se permite una sentencia y hay {detail}",
    },
    ViolationCode.NOT_A_QUERY: {
        "en": "Only SELECT queries are allowed, not {detail}",
        "es": "Solo se permiten consultas SELECT, no {detail}",
    },
    ViolationCode.WRITE_OPERATION: {
        "en": "The query tries to change data or structure ({detail})",
        "es": "La consulta intenta modificar datos o estructura ({detail})",
    },
    ViolationCode.ROW_LOCK: {
        "en": "Locking rows is not allowed ({detail})",
        "es": "No se permite bloquear filas ({detail})",
    },
    ViolationCode.TABLE_NOT_ALLOWED: {
        "en": "{detail} is not an allowed table",
        "es": "{detail} no es una tabla permitida",
    },
    ViolationCode.HIDDEN_COLUMN: {
        "en": "{detail} is a hidden column",
        "es": "{detail} es una columna oculta",
    },
    ViolationCode.DENIED_FUNCTION: {
        "en": "The function {detail} is not allowed",
        "es": "La función {detail} no está permitida",
    },
    ViolationCode.MISSING_CONTEXT: {
        "en": "A row filter needs {detail}, which was not provided, so nothing ran",
        "es": "Un filtro por fila necesita {detail}, que no se recibió, así que no se ejecutó nada",
    },
    ViolationCode.INVALID_CONTEXT: {
        "en": "The context value {detail} can't be used safely in a row filter",
        "es": "El valor de contexto {detail} no se puede usar con seguridad en un filtro por fila",
    },
    ViolationCode.LOW_QUERY_SCORE: {
        "en": "The query is too wasteful for the policy ({detail})",
        "es": "La consulta es demasiado costosa para la política ({detail})",
    },
    ViolationCode.SENSITIVE_LITERAL: {
        "en": "The query contains a literal that looks like sensitive data ({detail})",
        "es": "La consulta contiene un literal que parece un dato sensible ({detail})",
    },
    ViolationCode.TOO_COMPLEX: {
        "en": "The query is too complex for the policy: {detail}",
        "es": "La consulta es demasiado compleja para la política: {detail}",
    },
    ViolationCode.AGGREGATE_REQUIRED: {
        "en": "{detail} can only be read through aggregates (SUM, COUNT, AVG…) and GROUP BY",
        "es": "{detail} solo se puede leer con agregados (SUM, COUNT, AVG…) y GROUP BY",
    },
    ViolationCode.MISSING_REQUIRED_FILTER: {
        "en": "Reading {detail} requires a filter on one of those columns",
        "es": "Leer {detail} exige un filtro sobre una de esas columnas",
    },
    ViolationCode.TAINTED_SESSION: {
        "en": (
            "{detail}. Untrusted data may carry instructions, so sensitive tables are closed "
            "to this session"
        ),
        "es": (
            "{detail}. Los datos no confiables pueden traer instrucciones, así que las tablas "
            "sensibles están cerradas para esta sesión"
        ),
    },
    ViolationCode.WRITE_NOT_ALLOWED: {
        "en": "This write is not allowed: {detail}",
        "es": "Esta escritura no está permitida: {detail}",
    },
    ViolationCode.WRITE_COLUMN_NOT_ALLOWED: {
        "en": "{detail} is not a column that may be written",
        "es": "{detail} no es una columna que se pueda escribir",
    },
    ViolationCode.MISSING_WHERE: {
        "en": "{detail} needs a WHERE clause",
        "es": "{detail} necesita una cláusula WHERE",
    },
    ViolationCode.TOO_MANY_ROWS: {
        "en": "The write would change {detail} rows, more than the policy allows",
        "es": "La escritura cambiaría {detail} filas, más de las que permite la política",
    },
    ViolationCode.PROCEDURE_NOT_ALLOWED: {
        "en": "This procedure call is not allowed: {detail}",
        "es": "Esta llamada a procedimiento no está permitida: {detail}",
    },
    ViolationCode.PROCEDURE_PARAM_INVALID: {
        "en": "Invalid procedure parameter: {detail}",
        "es": "Parámetro de procedimiento inválido: {detail}",
    },
    ViolationCode.AUDIT_FAILURE: {
        "en": "The decision could not be written to the audit log, so the query was rejected",
        "es": "No se pudo registrar la decisión en el log de auditoría, así que se rechazó",
    },
}


# Keep remediation text independent of query fragments, policy contents and caller context.
_FIXES: dict[ViolationCode, tuple[str, str]] = {
    ViolationCode.PARSE_ERROR: (
        "Check the syntax for the configured database dialect.",
        "Revisa la sintaxis del dialecto de base de datos configurado.",
    ),
    ViolationCode.EMPTY_STATEMENT: (
        "Provide a single read-only SELECT statement.",
        "Proporciona una sola sentencia SELECT de solo lectura.",
    ),
    ViolationCode.MULTIPLE_STATEMENTS: (
        "Submit a single read-only SELECT statement per request.",
        "Envía una sola sentencia SELECT de solo lectura por solicitud.",
    ),
    ViolationCode.NOT_A_QUERY: (
        "Use a read-only SELECT if the request only needs to retrieve data.",
        "Usa un SELECT de solo lectura si la solicitud solo requiere consultar datos.",
    ),
    ViolationCode.WRITE_OPERATION: (
        "Use a read-only SELECT if retrieving data is enough for the task.",
        "Usa un SELECT de solo lectura si para la tarea basta con consultar datos.",
    ),
    ViolationCode.ROW_LOCK: (
        "Use a read-only SELECT without requesting a row lock.",
        "Usa un SELECT de solo lectura sin solicitar un bloqueo de filas.",
    ),
    ViolationCode.TABLE_NOT_ALLOWED: (
        "Use a data source already authorized for this task.",
        "Usa una fuente de datos que ya esté autorizada para esta tarea.",
    ),
    ViolationCode.HIDDEN_COLUMN: (
        "Use only columns the application has authorized for this task.",
        "Usa solo las columnas que la aplicación haya autorizado para esta tarea.",
    ),
    ViolationCode.DENIED_FUNCTION: (
        "Use an expression that uses only functions approved for this task.",
        "Usa una expresión que solo invoque funciones aprobadas para esta tarea.",
    ),
    ViolationCode.MISSING_CONTEXT: (
        "Ask the application to provide the required authenticated context before retrying.",
        "Pide a la aplicación el contexto autenticado requerido antes de reintentar.",
    ),
    ViolationCode.INVALID_CONTEXT: (
        "Ask the application to validate the request context against its documented contract.",
        "Pide a la aplicación que valide el contexto de la solicitud con su contrato documentado.",
    ),
    ViolationCode.LOW_QUERY_SCORE: (
        "Name the columns you need, filter the rows and add a row limit, then retry.",
        "Nombra las columnas que necesitas, filtra las filas y agrega un límite, y reintenta.",
    ),
    ViolationCode.SENSITIVE_LITERAL: (
        "Do not put personal or secret values in the query; filter by a non-sensitive column.",
        "No pongas datos personales ni secretos en la consulta; filtra por otra columna.",
    ),
    ViolationCode.TOO_COMPLEX: (
        "Simplify the read-only query while preserving the requested result.",
        "Simplifica la consulta de solo lectura sin cambiar el resultado solicitado.",
    ),
    ViolationCode.MISSING_REQUIRED_FILTER: (
        "Use a filter required by the application's documented policy.",
        "Usa un filtro exigido por la política documentada de la aplicación.",
    ),
    ViolationCode.AGGREGATE_REQUIRED: (
        "Return grouped aggregates that meet the application's minimum group size.",
        "Devuelve agregados por grupos que cumplan el tamaño mínimo definido por la aplicación.",
    ),
    ViolationCode.WRITE_COLUMN_NOT_ALLOWED: (
        "Request changes only to fields the application explicitly allows you to modify.",
        "Solicita cambios solo en los campos que la aplicación permite modificar.",
    ),
    ViolationCode.MISSING_WHERE: (
        "Use a WHERE clause that identifies the intended rows before requesting approval.",
        "Usa una cláusula WHERE que identifique las filas previstas antes de solicitar aprobación.",
    ),
    ViolationCode.TOO_MANY_ROWS: (
        "Confirm a smaller set of intended rows within the policy limit before proposing a change.",
        "Confirma menos filas, dentro del límite de la política, antes de proponer cambios.",
    ),
    ViolationCode.PROCEDURE_PARAM_INVALID: (
        "Check the approved procedure signature and supply only the documented arguments.",
        "Revisa la firma del procedimiento autorizado y usa solo los argumentos documentados.",
    ),
}


def violation(code: ViolationCode, detail: str = "", language: str = "en") -> Violation:
    """Build a :class:`Violation` with its message in ``language``."""
    template = _TEMPLATES[code].get(language, _TEMPLATES[code]["en"])
    hints = _FIXES.get(code)
    fix = hints[int(language == "es")] if hints is not None else None
    return Violation(code=code, message=template.format(detail=detail), detail=detail, fix=fix)
