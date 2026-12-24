// SPDX-License-Identifier: AGPL-3.0-only

/**
 * The one time helper of the panel (P24.22, docs/panel/panel.md "Times", ADR-0064): every instant reads
 * as UTC in one format, "2026-12-21 14:05 UTC", never AM/PM and never a zone-less clock. The reader's
 * own time is only the hover title (`localTitle`). The input is parsed with `Date` and written with the
 * `getUTC*` fields, so an offset ("…+03:00") is converted, not cut; an unreadable input comes back as it is.
 * This file holds the panel's only `Intl.DateTimeFormat`; the lint rule and the copy test refuse any other.
 */

const SECOND = 1_000;
const MINUTE = 60 * SECOND;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

function parse(iso: string): Date | null {
  if (iso === "") return null;
  const when = new Date(iso);
  return Number.isNaN(when.getTime()) ? null : when;
}

const two = (n: number) => String(n).padStart(2, "0");

function day(when: Date): string {
  return `${String(when.getUTCFullYear())}-${two(when.getUTCMonth() + 1)}-${two(when.getUTCDate())}`;
}

function clock(when: Date, seconds: boolean): string {
  const hm = `${two(when.getUTCHours())}:${two(when.getUTCMinutes())}`;
  return seconds ? `${hm}:${two(when.getUTCSeconds())}` : hm;
}

/** "2026-12-21T17:11:00+03:00" → "2026-12-21 14:11 UTC" (with `seconds`: "2026-12-21 14:11:00 UTC"). */
export function utcText(iso: string, options: { seconds?: boolean } = {}): string {
  const when = parse(iso);
  if (when === null) return iso;
  return `${day(when)} ${clock(when, options.seconds === true)} UTC`;
}

/** "2026-12-31T23:59:00-01:00" → "2027-01-01": the UTC day. */
export function utcDay(iso: string): string {
  const when = parse(iso);
  return when === null ? iso : day(when);
}

/** A span: "2026-12-21 13:48 UTC – 14:00 UTC" on one UTC day, both days written when it crosses one. */
export function utcRange(from: string, to: string): string {
  const start = parse(from);
  const end = parse(to);
  if (start === null || end === null) return `${utcText(from)} – ${utcText(to)}`;
  return day(start) === day(end)
    ? `${utcText(from)} – ${clock(end, false)} UTC`
    : `${utcText(from)} – ${utcText(to)}`;
}

/** An ISO-8601 instant inside free text: a day, "T", a clock (seconds and fraction optional) and a zone. */
const INSTANT = /\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})/g;

/**
 * MIA-written text with its instants in the one format (P24.23): "read-back at 2026-12-21T14:11:00Z: not
 * applied" → "read-back at 2026-12-21 14:11 UTC: not applied". Only an instant with a zone is rewritten; a
 * bare day ("2026-12-21") and a zone-less clock stay. Use it only on engine text (system audit notes,
 * outcomes, provenance lines), never on agent, admin or source free text, which stays as written (S-08).
 */
export function utcInText(text: string): string {
  return text.replace(INSTANT, (instant) => utcText(instant));
}

/**
 * How long ago (the "Last sync" and "Last call" ages): "Never" before the first one, relative under 7 days
 * ("Just now", "12 min ago", "3 h ago", "2 days ago"), else the UTC day ("2026-10-02"). The exact UTC
 * time goes in the element's title (`<UtcTime relative="age">`).
 */
export function ageText(at: string | null, now: Date = new Date()): string {
  if (at === null) return "Never";
  const when = parse(at);
  if (when === null) return at;
  const age = now.getTime() - when.getTime();
  if (age < MINUTE) return "Just now";
  if (age < HOUR) return `${String(Math.floor(age / MINUTE))} min ago`;
  if (age < DAY) return `${String(Math.floor(age / HOUR))} h ago`;
  if (age < 7 * DAY) {
    const days = Math.floor(age / DAY);
    return `${String(days)} ${days === 1 ? "day" : "days"} ago`;
  }
  return day(when);
}

/**
 * When something planned happens: "2026-12-23 12:48 UTC (in about 48 min)". A moment that has passed or
 * is due within a minute reads "any moment now": the scheduler queues it on its next tick.
 */
export function aheadText(at: string, now: Date = new Date()): string {
  const when = parse(at);
  if (when === null) return at;
  const ahead = when.getTime() - now.getTime();
  if (ahead <= MINUTE) return "any moment now";
  const days = Math.round(ahead / DAY);
  const relative =
    ahead < HOUR
      ? `in about ${String(Math.ceil(ahead / MINUTE))} min`
      : ahead < DAY
        ? `in about ${String(Math.round(ahead / HOUR))} h`
        : `in about ${String(days)} ${days === 1 ? "day" : "days"}`;
  return `${utcText(at)} (${relative})`;
}

/**
 * How soon a token expires (P24.42), beside its UTC expiry: " (in 5 days)" within 30 days, " (in less than a
 * day)" under a day, "" further out or once passed (the token then reads Expired).
 */
export function expiresSoonText(at: string, now: Date = new Date()): string {
  const when = parse(at);
  if (when === null) return "";
  const ahead = when.getTime() - now.getTime();
  if (ahead <= 0 || ahead > 30 * DAY) return "";
  if (ahead < DAY) return " (in less than a day)";
  const days = Math.round(ahead / DAY);
  return ` (in ${String(days)} ${days === 1 ? "day" : "days"})`;
}

/**
 * The hover title of a relative time ("12 min ago"): the exact UTC time and the reader's own time,
 * "2026-12-21 14:11 UTC · Your time: 2026-12-21 17:11 GMT+3".
 */
export function ageTitle(iso: string): string {
  return `${utcText(iso)} · ${localTitle(iso)}`;
}

/** The reader's own time for a hover title: "Your time: 2026-12-21 17:11 GMT+3" (24 hour clock). */
export function localTitle(iso: string): string {
  const when = parse(iso);
  if (when === null) return iso;
  const parts = new Intl.DateTimeFormat("en-US", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
    timeZoneName: "shortOffset",
  }).formatToParts(when);
  const part = (type: Intl.DateTimeFormatPartTypes) =>
    parts.find((p) => p.type === type)?.value ?? "";
  // ICU names a zero offset "GMT" in browsers and "GMT+0" in some builds: one spelling
  const zone = part("timeZoneName").replace(/^GMT[+-]0$/, "GMT");
  return `Your time: ${part("year")}-${part("month")}-${part("day")} ${part("hour")}:${part("minute")} ${zone}`;
}

/**
 * "America/Los_Angeles" → "PST" (or "PDT"), the short name the browser knows; the zone id otherwise. The
 * one documented exception to UTC: a source publishes its day in its own zone (V-03), and the feed line
 * says so ("after 09:00 PST").
 */
export function zoneText(zone: string, now: Date = new Date()): string {
  try {
    const part = new Intl.DateTimeFormat("en-US", { timeZone: zone, timeZoneName: "short" })
      .formatToParts(now)
      .find((p) => p.type === "timeZoneName");
    return part?.value ?? zone;
  } catch {
    return zone;
  }
}
