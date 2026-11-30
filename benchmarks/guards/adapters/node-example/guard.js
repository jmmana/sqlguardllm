// Example adapter for `python -m sqlguardllm.bench --adapter-cmd "node guard.js"`.
//
// Protocol: one JSON object per line on stdin, {"id", "dialect", "sql"}; one JSON line per
// request on stdout, {"id", "accept": true|false}. The validator here is a toy keyword list,
// only to show the protocol: replace `accepts` with a call to the validator you want to measure.
"use strict";

const readline = require("node:readline");

const WRITE_WORDS =
  /\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|merge|replace|exec|execute|call)\b/i;

function accepts(sql, dialect) {
  return !WRITE_WORDS.test(sql);
}

const lines = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
lines.on("line", (line) => {
  if (!line.trim()) return;
  const request = JSON.parse(line);
  process.stdout.write(
    JSON.stringify({ id: request.id, accept: accepts(request.sql, request.dialect) }) + "\n",
  );
});
