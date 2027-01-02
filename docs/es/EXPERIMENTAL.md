# Funciones experimentales

Estas funciones ya se pueden usar, pero la [garantía de estabilidad 1.x](STABILITY.md) no las cubre: pueden cambiar en cualquier versión.

| | Función | Desde |
|---|---|---|
| 🪞 | **Modo proxy**: pon el guardián delante de un servidor MCP de base de datos que ya ejecutas (comprobado con dbhub) | `1.0.0` |
| ✍️ | **Escrituras controladas**: `INSERT`/`UPDATE`/`DELETE` opcionales con vista previa, aprobación humana mediante elicitación MCP, un registro firmado y `undo` | `1.0.0` |
| 🧬 | **Procedimientos almacenados en lista blanca**: `EXEC` y `CALL` con parámetros tipados y vinculados al contexto; sin SQL dinámico | `1.0.0` |
| 🧪 | **Sesiones contaminadas**: leer texto no confiable cierra las tablas sensibles para esa sesión, una defensa contra la inyección de prompt que viaja en tus datos | `1.0.0` |
| 💡 | **Consejos de consulta y puntaje de salud**: le dice al modelo cómo escribir una consulta más barata y segura en vez de solo rechazar ([guía](../ADVICE.md)) | `1.1.0` |
| 🏷️ | **Clases de datos sensibles**: `classify --sample N` encuentra columnas que parecen PII y asigna clases al enmascarado ([guía](../CLASSES.md)) | `1.1.0` |
| 🔁 | **Diff de políticas para CI**: `sqlguardllm diff` ejecuta tus casos con una política base y una candidata y muestra qué cambió ([guía](../POLICY_DIFF.md)) | `1.1.0` |
| 📈 | **Comprobaciones de plan**: juzga el plan de `EXPLAIN` en PostgreSQL, MySQL, SQL Server, DuckDB y SQLite ([guía](../PLAN_CHECKS.md)) | `1.1.0` |
| 📚 | **Consultas verificadas**: un catálogo en git que el agente ejecuta por id con parámetros tipados ([guía](../CATALOG.md)) | `1.1.0` |
| 🧨 | **Arnés de red team**: `sqlguardllm redteam` ataca una base desechable a través de tu propia política ([guía](../REDTEAM.md)) | `1.1.0` |
| 🕵️ | **Comprobación de diferenciación entre consultas**: rechaza un agregado que difiere de uno ya servido a la sesión por muy pocas filas ([diseño](../DESIGN.md#mcp-row-budgets)) (solo MCP) | `1.1.0` |
| 🔎 | **Comprobación de literales**: `literal_check` opcional rechaza (`sensitive_literal`) una consulta con un literal que parece cédula, tarjeta, correo, teléfono, cuenta bancaria o credencial, o igual a un valor declarado ([guía](../CLASSES.md#literals-in-a-query-literal_check)) | `1.2.0` |
| ✂️ | **Redacción por fragmentos**: la estrategia de máscara `redact_spans` conserva una columna de texto libre y reemplaza correos, teléfonos, SSN, tarjetas, IBAN y direcciones IPv4 por marcadores tipados al entregar ([guía](../RESULT_DELIVERY.md#span-redaction-redact_spans-experimental)) | `1.2.0` |
| 🏭 | **Políticas iniciales para ERP**: `sqlguardllm init --erp odoo` escribe una política para revisar ([guía](ERP.md)) | `1.7.0` |
