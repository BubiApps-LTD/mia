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

export const ReachabilityContext = createContext<Reachability>(createReachability());

export function useReachability(): ReachabilityState {
  const store = useContext(ReachabilityContext);
  return useSyncExternalStore(store.subscribe, store.get, store.get);
}
