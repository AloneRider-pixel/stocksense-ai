// Three signs, three sentences. The page printed "-1.0% smaller miss than persistence" on
// 2 January 2027, the first day the improvement went negative, because the adjective was
// fixed in the template instead of following the number. A test that only covered the
// positive case is what let that through, so every case here is one the page can print.
import assert from "node:assert/strict";
import { directionSentence, missComparison, missParts } from "../src/lib/missWords.js";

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

// One frame everywhere. The hero and the track-record block said different things about the
// same figures on 2 January - "loses to a coin-flip rule" in one, "level with" in the other -
// which reads as spin to anyone who scrolls. The sentence now always states the sign first and
// then whether the gap clears the noise, so those two facts can never be split again.
const live = directionSentence(48.0, 52.0, 200);
assert.ok(live.startsWith("Direction is behind always-up: 48.0% against 52.0%"), live);
assert.ok(live.includes("a 4.0-point gap"), live);
assert.ok(live.includes("smaller than the 5.0-point standard error"), live);
assert.ok(live.includes("inside the noise"), live);

const ahead = directionSentence(56.0, 51.0, 200);
assert.ok(ahead.startsWith("Direction is ahead of always-up"), ahead);
assert.ok(ahead.includes("outside the noise"), ahead);

const big = directionSentence(40.0, 52.0, 200);
assert.ok(big.startsWith("Direction is behind always-up"), big);
assert.ok(big.includes("larger than the"), big);
assert.ok(big.includes("outside the noise"), big);

const tie = directionSentence(50.0, 50.0, 200);
assert.ok(tie.startsWith("Direction is level with always-up"), tie);
assert.ok(tie.includes("inside the noise"), tie);

assert.equal(directionSentence(null, 52.0, 200), null);
assert.equal(directionSentence(48.0, null, 200), null);
assert.equal(directionSentence(48.0, 52.0, 0), null);

// The word and the noise verdict must never contradict the numbers they print.
for (const [m, b] of [[48, 52], [52, 48], [55, 50], [45, 50], [50, 50]]) {
  const s = directionSentence(m, b, 200);
  const word = s.split(" ")[2];
  if (m < b) assert.equal(word, "behind", s);
  if (m > b) assert.equal(word, "ahead", s);
  if (m === b) assert.equal(word, "level", s);
}
console.log("PASS one direction frame, sign first then noise");
