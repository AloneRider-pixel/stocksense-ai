// The signed-in header's time-of-day greeting.
//
// The app is an NSE-equity product: stored sessions, the "checked" stamp and
// the forecast timestamps are all shown in Asia/Kolkata, so the greeting reads
// that clock too. It used to be a fixed "Good evening" string, which told a
// visitor at 10:17 IST that it was evening.
//
// A caller may pass another zone (a future per-account setting); an unknown or
// missing zone falls back to the product clock rather than throwing.

export const PRODUCT_TIME_ZONE = "Asia/Kolkata";

function resolveTimeZone(timeZone) {
  if (!timeZone) return PRODUCT_TIME_ZONE;
  try {
    new Intl.DateTimeFormat("en-GB", { timeZone });
    return timeZone;
  } catch {
    return PRODUCT_TIME_ZONE;
  }
}

// Hour of the day (0-23) at `date` in `timeZone`.
export function hourIn(date = new Date(), timeZone = PRODUCT_TIME_ZONE) {
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: resolveTimeZone(timeZone),
    hour: "2-digit",
    hourCycle: "h23",
  }).formatToParts(date);
  const hour = parts.find((part) => part.type === "hour");
  return hour ? Number(hour.value) : 0;
}

// 05:00-11:59 morning, 12:00-16:59 afternoon, 17:00-20:59 evening, else night.
export function greetingFor(date = new Date(), timeZone = PRODUCT_TIME_ZONE) {
  const hour = hourIn(date, timeZone);
  if (hour >= 5 && hour < 12) return "Good morning";
  if (hour >= 12 && hour < 17) return "Good afternoon";
  if (hour >= 17 && hour < 21) return "Good evening";
  return "Good night";
}
