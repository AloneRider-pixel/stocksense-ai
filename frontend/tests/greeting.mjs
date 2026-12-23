// The header greeting must follow the product clock, not the visitor's browser
// clock and not a fixed string. Each case pins one instant in UTC and asserts
// the greeting at that instant in Asia/Kolkata (and once in another zone, to
// show the zone argument is honoured).
import assert from "node:assert/strict";
import { greetingFor, hourIn } from "../src/lib/greeting.js";

const cases = [
  // instant (UTC)          zone                 expected hour, expected greeting
  ["2026-12-23T04:47:00Z", "Asia/Kolkata", 10, "Good morning"], // the reported bug: 10:17 IST said "Good evening"
  ["2026-12-23T00:00:00Z", "Asia/Kolkata", 5, "Good morning"],
  ["2026-12-23T06:29:00Z", "Asia/Kolkata", 11, "Good morning"],
  ["2026-12-23T06:30:00Z", "Asia/Kolkata", 12, "Good afternoon"],
  ["2026-12-23T11:29:00Z", "Asia/Kolkata", 16, "Good afternoon"],
  ["2026-12-23T11:30:00Z", "Asia/Kolkata", 17, "Good evening"],
  ["2026-12-23T15:29:00Z", "Asia/Kolkata", 20, "Good evening"],
  ["2026-12-23T15:30:00Z", "Asia/Kolkata", 21, "Good night"],
  ["2026-12-23T18:30:00Z", "Asia/Kolkata", 0, "Good night"],
  ["2026-12-23T04:47:00Z", "America/Los_Angeles", 20, "Good evening"], // same instant, that zone's evening
  ["2026-12-23T04:47:00Z", "Not/AZone", 10, "Good morning"], // unknown zone falls back to the product clock
];

for (const [instant, zone, expectedHour, expectedGreeting] of cases) {
  const date = new Date(instant);
  assert.equal(hourIn(date, zone), expectedHour, `hour at ${instant} in ${zone}`);
  assert.equal(greetingFor(date, zone), expectedGreeting, `greeting at ${instant} in ${zone}`);
}

// Noon and midnight edges in the default zone, expressed as UTC instants.
assert.equal(greetingFor(new Date("2026-06-30T18:30:00Z")), "Good night");
assert.equal(greetingFor(new Date("2026-06-30T06:30:00Z")), "Good afternoon");

console.log(`greeting: ${cases.length + 2} cases passed`);
