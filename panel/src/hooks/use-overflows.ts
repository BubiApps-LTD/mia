// SPDX-License-Identifier: AGPL-3.0-only

import { type RefObject, useLayoutEffect, useState } from "react";

/**
 * Whether a scroll box holds more than it shows (`scrollHeight > clientHeight`), measured on mount, when
 * `content` changes and whenever the box resizes (P24.69).
 */
export function useOverflows(ref: RefObject<HTMLElement | null>, content?: unknown): boolean {
  const [overflows, setOverflows] = useState(false);
  useLayoutEffect(() => {
    const box = ref.current;
    if (box === null) return;
    const measure = () => {
      setOverflows(box.scrollHeight > box.clientHeight);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(box);
    return () => {
      observer.disconnect();
    };
  }, [ref, content]);
  return overflows;
}
