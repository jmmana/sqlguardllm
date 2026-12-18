# Protege los resultados antes de serializarlos

[English](../RESULT_DELIVERY.md)

Selecciona una `ResultPolicy` en el backend de confianza. En Python pasa un `Field(label, source, applied_mask)` por posición del resultado. La columna de origen y la máscara aplicada deben provenir de metadatos de proyección de confianza. Una etiqueta por sí sola es insuficiente. Pasa las filas como secuencias para conservar etiquetas duplicadas. Un origen desconocido, etiquetas o anchuras incompatibles o máscaras contradictorias impiden entregar todo el resultado. Las estrategias son `plain`, `null`, `redact`, `partial` (dos caracteres visibles) y `hash` (SHA-256 en UTF-8 para escalares). Una máscara de proyección coincidente se conserva.

## Redacción por tramos (`redact_spans`, experimental)

`redact_spans` conserva útil una columna de texto libre y reemplaza solo los datos personales estructurados de cada valor por marcadores tipados: `<EMAIL>`, `<PHONE>`, `<NATIONAL_ID>` (formato SSN de EE. UU., con separadores), `<CARD>` (13 a 19 dígitos que pasan Luhn), `<IBAN>` (módulo 97) e `<IP>` (IPv4). Los detectores son expresiones regulares deterministas, sin dependencia de ML. Los solapes se funden en un solo marcador y un marcador nunca contiene parte del original. `NULL` sigue siendo `NULL`, los números pasan y cualquier otro tipo no textual se rechaza.

Dónde se aplica: solo en `ResultPolicy` sobre un campo que el SQL no enmascaró (`applied_mask` es `None`). Si el guard ya lo enmascaró (`null`, `redact`, `redact_spans`) el valor se deja tal cual; otra máscara previa (`hash`, `partial`) rechaza todo el resultado. En cualquier ruta que solo reescribe SQL (`masked_columns`, `data_classes`, herramienta `query` de MCP sin `ResultPolicy`, servidor HTTP, CLI, `enforce`, `wrap`) el SQL se reescribe a la máscara total `'***'`, igual que `redact`: el valor original nunca vuelve. Las escrituras controladas muestran `***`.

Una aplicación puede añadir detectores (por ejemplo con Presidio) sin dependencia en el núcleo: `ResultPolicy(campos, detectors=[mi_detector])`. Un detector que falla o devuelve un tramo inválido rechaza todo el resultado.

Esto no impide la inferencia de atributos por contexto (tema, estilo, detalles raros). Para eso, oculta la columna o usa `aggregate_only`.

Desde el clon ejecuta `uv run python examples/result_delivery.py`. Soporte ve `[[1, '***']]` y facturación ve el correo sintético. Para MCP pasa `result_policy=policies["support"]` a `create_server`, o un mapa completo por rol con políticas autenticadas. La herramienta query resuelve columnas directas y alias de una tabla sin prefijo en una ruta de búsqueda de confianza. Rechaza expresiones, joins, estrellas y orígenes desconocidos. Configura relaciones verificadas y tipos de datos estables. Las herramientas de escritura son incompatibles. La auditoría omite el SQL y las filas. Mantén las restricciones de acceso e inferencia en la política de consultas.
