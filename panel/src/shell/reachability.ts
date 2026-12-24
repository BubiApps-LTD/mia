// SPDX-License-Identifier: AGPL-3.0-only

import { createContext, useContext, useSyncExternalStore } from "react";

/**
 * Whether the panel can reach the MIA server (P24.35, OPS-17). The query and mutation caches mark it:
 * a network rejection (openapi-fetch passes the browser's `TypeError` through) marks it unreachable,
 * any answered request marks it reachable again. An HTTP error such as a 500 is an answer, not an
 * unreachable server.
 */
export interface ReachabilityState {
  /** When the first failed request of the current outage ended, ISO 8601; null while reachable. */
  unreachableSince: string | null;
}

export interface Reachability {
  get: () => ReachabilityState;
  subscribe: (listener: () => void) => () => void;
  /** Keeps the first time of an outage; later failures do not move it. */
  markUnreachable: (at?: Date) => void;
  markReachable: () => void;
}

const REACHABLE: ReachabilityState = { unreachableSince: null };

export function createReachability(): Reachability {
  let state = REACHABLE;
  const listeners = new Set<() => void>();
  const set = (next: ReachabilityState) => {
    if (next.unreachableSince === state.unreachableSince) return;
    state = next;
    for (const listener of listeners) listener();
  };
  return {
    get: () => state,
    subscribe: (listener) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    markUnreachable: (at = new Date()) => {
      if (state.unreachableSince !== null) return;
      set({ unreachableSince: at.toISOString() });
    },
    markReachable: () => {
      set(REACHABLE);
    },
  };
}

/** A network failure: the request never got an answer. */
export function isNetworkError(error: unknown): boolean {
  return error instanceof TypeError;
}

/**
 * The `retry` of a read that should not wait on a real error (P24.48, GROWTH-09): a network rejection
 * (a request the browser cancelled, such as net::ERR_NETWORK_CHANGED) is tried twice more; an HTTP
 * error such as a 404 or a 500 is an answer and shows at once. Same-origin re-reads only (U-05).
 */
export function retryNetworkOnly(failureCount: number, error: Error): boolean {
  return isNetworkError(error) && failureCount < 2;
}

/** The pause before a network retry: short, because a one-off abort answers on the next try. */
export function networkRetryDelay(attempt: number): number {
  return Math.min(250 * 2 ** attempt, 2_000);
}

export const ReachabilityContext = createContext<Reachability>(createReachability());

export function useReachability(): ReachabilityState {
  const store = useContext(ReachabilityContext);
  return useSyncExternalStore(store.subscribe, store.get, store.get);
}
