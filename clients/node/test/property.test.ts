// Property-based tests (fast-check): thousands of generated server answers and inputs.
import fc from "fast-check";
import { describe, expect, it } from "vitest";
import { SqlGuard, SqlGuardError } from "../src/index";

type Sent = { url: string; body: unknown };

/** A client whose fetch answers with the given status and body, recording what was sent. */
function clientAnswering(status: number, body: string, baseUrl = "http://guard.test", sent: Sent[] = []): SqlGuard {
  const fetch = async (url: string | URL | Request, init?: RequestInit) => {
    sent.push({ url: String(url), body: init?.body ? JSON.parse(String(init.body)) : undefined });
    return new Response(body, { status });
  };
  return new SqlGuard({ baseUrl, fetch: fetch as typeof globalThis.fetch, timeoutMs: 1000 });
}

const checkShaped = fc.record(
  { ok: fc.jsonValue(), sql: fc.jsonValue(), tables: fc.jsonValue(), applied_filters: fc.jsonValue(), violations: fc.jsonValue() },
  { requiredKeys: [] },
).map((o) => JSON.stringify(o));
const anyBody = fc.oneof(fc.string(), fc.json(), checkShaped);

describe("properties", () => {
  it("fails closed: any server answer gives a valid result or a SqlGuardError, never ok without SQL", async () => {
    await fc.assert(
      fc.asyncProperty(fc.integer({ min: 200, max: 599 }), anyBody, async (status, body) => {
        try {
          const result = await clientAnswering(status, body).check("SELECT 1");
          if (result.ok) expect(typeof result.sql).toBe("string");
          expect(Array.isArray(result.violations)).toBe(true);
        } catch (error) {
          expect(error).toBeInstanceOf(SqlGuardError);
        }
      }),
      { numRuns: 2000 },
    );
  });

  it("sends any SQL and JSON context unchanged, to the base URL without trailing slashes", async () => {
    const context = fc.dictionary(fc.string(), fc.jsonValue());
    await fc.assert(
      fc.asyncProperty(fc.string(), fc.option(context, { nil: null }), fc.nat({ max: 5 }), async (sql, ctx, slashes) => {
        const sent: Sent[] = [];
        const answer = JSON.stringify({ ok: true, sql: "SELECT 1", tables: [], applied_filters: [], violations: [] });
        await clientAnswering(200, answer, `http://guard.test${"/".repeat(slashes)}`, sent).check(sql, ctx);
        expect(sent).toHaveLength(1);
        expect(sent[0]?.url).toBe("http://guard.test/v1/check");
        // Compare as JSON: JSON has no -0, so a -0 in the context is sent as 0.
        expect(sent[0]?.body).toEqual(JSON.parse(JSON.stringify({ sql, context: ctx })));
      }),
      { numRuns: 1000 },
    );
  });
});
