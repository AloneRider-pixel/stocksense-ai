// The comparison word has to follow the sign of the number, not the template's assumption
// that an improvement is always an improvement. On 2 January 2027 the figure went negative
// for the first time and the page printed "-1.0% smaller miss than persistence", which says
// the opposite of what the number means, in front of any visitor reading the record line.
// A negative improvement is a larger miss, so the sentence says "larger".
export function missComparison(gainPct) {
  if (gainPct == null || Number.isNaN(Number(gainPct))) return "no miss comparison against persistence";
  const gain = Number(gainPct);
  // Anything that rounds to 0.0 at one decimal is not a direction, it is a tie.
  if (Math.abs(gain) < 0.05) return "the same miss as persistence";
  const size = Math.abs(gain).toFixed(1);
  return gain > 0 ? `a ${size}% smaller miss than persistence` : `a ${size}% larger miss than persistence`;
}

// The hero and the dashboard show the figure and the words in separate elements, so they need
// the same decision split in two: the magnitude goes in the number, the direction goes in the
// label. "-1.0%" over the words "smaller miss than persistence" is the same lie as the
// one-sentence version, in a larger font.
export function missParts(gainPct) {
  if (gainPct == null || Number.isNaN(Number(gainPct))) {
    return { value: "\u2014", label: "miss against persistence" };
  }
  const gain = Number(gainPct);
  if (Math.abs(gain) < 0.05) return { value: "0.0%", label: "the same miss as persistence" };
  return {
    value: Math.abs(gain).toFixed(1) + "%",
    label: gain > 0 ? "smaller miss than persistence" : "larger miss than persistence",
  };
}

// One sentence, used everywhere the page states the direction record. The hero used to say
// "the model loses to a coin-flip rule and direction is no evidence of skill here" while the
// track-record block said "level with always-up ... smaller than the standard error" - two
// defensible sentences that a reader scrolling the page sees disagreeing about the same
// number, which reads as spin. The frame is now the one that is true in both directions:
// say the sign first, then say whether the gap clears the noise at this sample.
export function directionSentence(modelPct, basePct, scored) {
  if (modelPct == null || basePct == null || !scored) return null;
  const model = Number(modelPct);
  const base = Number(basePct);
  if (!Number.isFinite(model) || !Number.isFinite(base)) return null;
  const gap = model - base;
  const pModel = model / 100;
  const pBase = base / 100;
  const noisePp = 100 * Math.sqrt((pModel * (1 - pModel) + pBase * (1 - pBase)) / scored);
  const withinNoise = Math.abs(gap) < noisePp;
  const word = gap > 0 ? "ahead of" : gap < 0 ? "behind" : "level with";
  return (
    `Direction is ${word} always-up: ${model.toFixed(1)}% against ${base.toFixed(1)}% - ` +
    `a ${Math.abs(gap).toFixed(1)}-point gap, ${withinNoise ? "smaller" : "larger"} than the ` +
    `${noisePp.toFixed(1)}-point standard error for ${scored} scored forecasts, so the difference ` +
    `is ${withinNoise ? "inside" : "outside"} the noise at this sample.`
  );
}
