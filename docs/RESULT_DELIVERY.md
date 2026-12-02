# Protect result fields before serialization

[Español](es/RESULT_DELIVERY.md)

Select a `ResultPolicy` in trusted backend code. In Python, supply one `Field(label, source, applied_mask)` per driver ordinal. Source and prior mask must come from trusted projection metadata. A label alone cannot establish provenance. Supply rows as sequences so duplicate labels remain distinct. Unlisted sources, mismatched labels or widths, and incompatible masks refuse the entire result. Strategies are `plain`, `null`, `redact`, `partial` (two visible characters) and `hash` (UTF-8 SHA-256 for unmasked scalars). A matching projection mask is preserved.

From the checkout run `uv run python examples/result_delivery.py`. The synthetic support identity sees `[[1, '***']]`; billing sees the sample email. For MCP, pass `result_policy=policies["support"]` to `create_server`, or a complete role-to-policy mapping with an authenticated policy set. The query tool resolves direct columns and aliases from one unqualified table on a trusted database search path. Expressions, joins, stars and unknown lineage are refused. Configure only vetted relations and stable driver types. Write tools are incompatible. Audit sinks omit SQL; rows are never included in decision events. Result masking applies to delivery; keep access and inference restrictions in the query policy.
