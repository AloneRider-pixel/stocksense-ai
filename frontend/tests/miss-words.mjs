// Three signs, three sentences. The page printed "-1.0% smaller miss than persistence" on
// 2 January 2027, the first day the improvement went negative, because the adjective was
// fixed in the template instead of following the number. A test that only covered the
// positive case is what let that through, so every case here is one the page can print.
import assert from "node:assert/strict";
import { missComparison, missParts } from "../src/lib/missWords.js";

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

// The hero and the dashboard split the figure from the words, and the same rule has to hold
// there: the number carries the size, the label carries the direction.
assert.deepEqual(missParts(-1.04), { value: "1.0%", label: "larger miss than persistence" });
assert.deepEqual(missParts(2.2), { value: "2.2%", label: "smaller miss than persistence" });
assert.deepEqual(missParts(0), { value: "0.0%", label: "the same miss as persistence" });
assert.ok(!missParts(-1.04).value.includes("-"), "the size is a magnitude, the label carries the direction");
assert.ok(!missParts(-1.04).label.includes("smaller"), "a negative improvement must never read as smaller");
console.log("PASS the hero and dashboard split follows the sign too");
