// Three signs, three sentences. The page printed "-1.0% smaller miss than persistence" on
// 2 January 2027, the first day the improvement went negative, because the adjective was
// fixed in the template instead of following the number. A test that only covered the
// positive case is what let that through, so every case here is one the page can print.
import assert from "node:assert/strict";
import { missComparison } from "../src/lib/missWords.js";

assert.equal(missComparison(2.2), "a 2.2% smaller miss than persistence");
assert.equal(missComparison(-1.04), "a 1.0% larger miss than persistence");
assert.equal(missComparison(-5.75), "a 5.8% larger miss than persistence");
assert.equal(missComparison(0), "the same miss as persistence");
assert.equal(missComparison(0.01), "the same miss as persistence");
assert.equal(missComparison(null), "no miss comparison against persistence");

// The two ways the sentence can lie, stated as the invariant rather than as examples.
assert.ok(!missComparison(-5).includes("smaller"), "a negative improvement must never read as smaller");
assert.ok(!missComparison(5).includes("larger"), "a positive improvement must never read as larger");
assert.ok(!/\d/.test(missComparison(0)) || missComparison(0).includes("same"), "a tie carries no direction");

console.log("PASS the miss comparison follows the sign of the number");
