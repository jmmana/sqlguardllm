# Protege los resultados antes de serializarlos

[English](../RESULT_DELIVERY.md)

Selecciona una `ResultPolicy` en el backend de confianza. En Python pasa un `Field(label, source, applied_mask)` por posición del resultado. La columna de origen y la máscara aplicada deben provenir de metadatos de proyección de confianza. Una etiqueta por sí sola es insuficiente. Pasa las filas como secuencias para conservar etiquetas duplicadas. Un origen desconocido, etiquetas o anchuras incompatibles o máscaras contradictorias impiden entregar todo el resultado. Las estrategias son `plain`, `null`, `redact`, `partial` (dos caracteres visibles) y `hash` (SHA-256 en UTF-8 para escalares). Una máscara de proyección coincidente se conserva.

Desde el clon ejecuta `uv run python examples/result_delivery.py`. Soporte ve `[[1, '***']]` y facturación ve el correo sintético. Para MCP pasa `result_policy=policies["support"]` a `create_server`, o un mapa completo por rol con políticas autenticadas. La herramienta query resuelve columnas directas y alias de una tabla sin prefijo en una ruta de búsqueda de confianza. Rechaza expresiones, joins, estrellas y orígenes desconocidos. Configura relaciones verificadas y tipos de datos estables. Las herramientas de escritura son incompatibles. La auditoría omite el SQL y las filas. Mantén las restricciones de acceso e inferencia en la política de consultas.
