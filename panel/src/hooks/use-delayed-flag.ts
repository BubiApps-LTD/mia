// SPDX-License-Identifier: AGPL-3.0-only

import { useEffect, useState } from "react";

/** A skeleton waits this long, so an answer faster than this never flashes a placeholder (P13.13). */
export const SKELETON_DELAY_MS = 300;

/** True once `active` has stayed true for `delay` ms; false again as soon as it turns false. */
export function useDelayedFlag(active: boolean, delay = SKELETON_DELAY_MS): boolean {
  const [shown, setShown] = useState(false);
  useEffect(() => {
    if (!active) return;
    const timer = window.setTimeout(() => {
      setShown(true);
    }, delay);
    return () => {
      window.clearTimeout(timer);
      setShown(false);
    };
  }, [active, delay]);
  return active && shown;
}
