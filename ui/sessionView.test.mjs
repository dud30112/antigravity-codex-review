import test from "node:test";
import assert from "node:assert/strict";
import { clipText } from "./src/sessionView.ts";

for (const [limit, suffix] of [[240, "…"], [1000, "... [truncated]"]]) {
  test(`preserve full characters at ${limit} and only mark actual truncation`, () => {
    for (const last of ["🚀", "𠮷", "👩🏽‍💻", "e\u0301", "🇨🇳"]) {
      const exact = "中".repeat(limit - 1) + last;
      assert.equal(clipText(exact, limit, suffix), exact);
      assert.equal(clipText(exact + "文", limit, suffix), exact + suffix);
    }
  });
}
