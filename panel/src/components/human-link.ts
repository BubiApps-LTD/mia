// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import { AUTH_QUERY_KEY } from "@/api/queries";

// The logic of the single-use human pages (P24.07); their shared components are in human-page.tsx.

/** The link no longer opens: it expired, was used in this browser, or the server says only "gone". */
export type GoneKind = "expired" | "used" | "gone";

/** A 404 of a link route: the server never says which of unknown, used or expired (one message). */
export class LinkGoneError extends Error {
  constructor() {
    super("This link no longer works.");
    this.name = "LinkGoneError";
  }
}

/** A 401 of a link route: the panel session ended while the page was open. */
export class SessionEndedError extends Error {
  constructor() {
    super("Your session ended.");
    this.name = "SessionEndedError";
  }
}

const USED_KEY = "mia:used-links";

function usedLinks(): string[] {
  try {
    const raw = window.sessionStorage.getItem(USED_KEY);
    const parsed: unknown = raw === null ? [] : JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((v): v is string => typeof v === "string") : [];
  } catch {
    return [];
  }
}

/**
 * Remember, for this browser tab only, that this page used its link (the link is dead from then on), so a
 * reload or a second submit says "already used" instead of the server's undistinguished "gone".
 */
export function markLinkUsed(linkId: string): void {
  try {
    const seen = usedLinks().filter((id) => id !== linkId);
    window.sessionStorage.setItem(USED_KEY, JSON.stringify([...seen, linkId].slice(-20)));
  } catch {
    // storage off: the page falls back to the server's one message
  }
}

/** Which "gone" state a 404 means: used here, past its expiry, or unknown. */
export function goneKind(
  linkId: string,
  expiresAt: string | null,
  now: Date = new Date(),
): GoneKind {
  if (usedLinks().includes(linkId)) return "used";
  if (expiresAt !== null && Date.parse(expiresAt) <= now.getTime()) return "expired";
  return "gone";
}

let sessionEnded = false;

/** Whether the sign-in shows "Your session ended" (set by a 401, cleared by the next sign-in). */
export function sessionEndedNote(): boolean {
  return sessionEnded;
}

export function clearSessionEnded(): void {
  sessionEnded = false;
}

/**
 * The session ended while the page was open (a 401): the page shows the sign-in again and, once signed in,
 * the same page with the same link.
 */
export function useSessionEnded(): () => void {
  const queryClient = useQueryClient();
  return () => {
    sessionEnded = true;
    void queryClient.invalidateQueries({ queryKey: AUTH_QUERY_KEY });
  };
}

/** Sign in again when the page's own query found the session ended (a 401 of the link route). */
export function useSessionEndedQuery(error: Error | null): void {
  const ended = useSessionEnded();
  const lost = error instanceof SessionEndedError;
  useEffect(() => {
    if (lost) ended();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per lost session
  }, [lost]);
}

/** The response status of a link route as the page's error: 401 session ended, 404 link gone. */
export function linkFailure(status: number, message: string): Error {
  if (status === 401) return new SessionEndedError();
  if (status === 404) return new LinkGoneError();
  return new Error(message);
}

/** Six digits are an authenticator code; anything else is the password (the password has 8 or more). */
const CODE = /^\d{6}$/;

/**
 * The re-authentication body from the one input: `totp_code` for a code (TOTP on), else `password`. The
 * value is never trimmed: a password may begin or end with spaces (" 123456 " is a valid password), so only
 * exactly six digits as typed count as a code.
 */
export function reauthBody(
  value: string,
  totp: boolean,
): { password?: string; totp_code?: string } {
  if (totp && CODE.test(value)) return { totp_code: value };
  return { password: value };
}
