# Protect result fields before serialization

[Español](es/RESULT_DELIVERY.md)

Select a `ResultPolicy` in trusted backend code. In Python, supply one `Field(label, source, applied_mask)` per driver ordinal. Source and prior mask must come from trusted projection metadata. A label alone cannot establish provenance. Supply rows as sequences so duplicate labels remain distinct. Unlisted sources, mismatched labels or widths, and incompatible masks refuse the entire result. Strategies are `plain`, `null`, `redact`, `redact_spans` (experimental, see below), `partial` (two visible characters) and `hash` (UTF-8 SHA-256 for unmasked scalars). A matching projection mask is preserved.

## Span redaction (`redact_spans`, experimental)

`redact_spans` keeps a free-text column useful (ticket bodies, comments, notes) and replaces only the structured personal data inside each value with typed placeholders: `<EMAIL>`, `<PHONE>`, `<NATIONAL_ID>` (US SSN format, with separators), `<CARD>` (13 to 19 digits that pass the Luhn check), `<IBAN>` (mod-97 check) and `<IP>` (IPv4). The detectors are deterministic regular expressions, with no ML dependency: the same input gives the same output. Overlapping matches merge into one placeholder, so no fragment of a matched span survives, and a placeholder never contains part of the original. `NULL` stays `NULL`, numbers pass through, and any other non-text type is refused.

Where it applies:

| Path | What happens |
|---|---|
| `ResultPolicy` (`protect`, and the MCP server with `result_policy`) on a field whose SQL was not masked (`applied_mask` is `None`) | Spans are redacted in each string value. |
| `ResultPolicy` on a field the guard already masked (`applied_mask` is `null`, `redact` or `redact_spans`) | The value is already whole-masked; it is kept as is. Any other prior mask (`hash`, `partial`) refuses the whole result. |
| `masked_columns`, `data_classes` or the MCP `query` tool without a `ResultPolicy`, the HTTP server, the CLI, `Guard.enforce` and `wrap` (everything that only rewrites SQL) | sqlguardllm never sees the rows, so the SQL is rewritten to the whole-value mask `'***'`, exactly like `redact`. The raw value never comes back. |
| Controlled writes (`write_runtime`) | Row snapshots show `***`, like every masked column. |

So to get spans back, the column must not be masked in SQL by the guard (leave it out of `masked_columns`, or use an application role that can read it) and the trusted backend lists it in `ResultPolicy({"tickets.body": "redact_spans"})`. If a policy says `redact_spans` and the rows go through a path that cannot redact spans, the result is `***`, never the raw text.

An application can add detectors, for example one wrapping Presidio, without any core dependency: `ResultPolicy(fields, detectors=[my_detector])`. A detector takes the text and returns `(start, end, LABEL)` spans (`LABEL` is `A-Z`, `0-9` and `_`). A detector that raises, or returns an invalid span or label, refuses the whole result.

This does not stop attribute inference from context. Topic, style, rare details and names still identify people, and no span redaction can remove that. For columns where that matters, hide the column or use `aggregate_only`. Known limits: detectors cover Latin digits (not full-width digits), the SSN format with separators, and IPv4 only; a version string such as `1.2.3.4` is treated as an IP.

From the checkout run `uv run python examples/result_delivery.py`. The synthetic support identity sees `[[1, '***']]`; billing sees the sample email. For MCP, pass `result_policy=policies["support"]` to `create_server`, or a complete role-to-policy mapping with an authenticated policy set. The query tool resolves direct columns and aliases from one unqualified table on a trusted database search path. Expressions, joins, stars and unknown lineage are refused. Configure only vetted relations and stable driver types. Write tools are incompatible. Audit sinks omit SQL; rows are never included in decision events. Result masking applies to delivery; keep access and inference restrictions in the query policy.
