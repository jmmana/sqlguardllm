# Node example adapter

A minimal adapter for the JSON-lines protocol of `python -m sqlguardllm.bench`
(see [docs/BENCHMARK.md](../../../../docs/BENCHMARK.md)). `guard.js` is a toy keyword list
that shows the protocol; swap `accepts` for the validator you want to measure.

```bash
uv run python -m sqlguardllm.bench --adapter-cmd "node benchmarks/guards/adapters/node-example/guard.js"
```

Needs Node 18 or later and no packages.
