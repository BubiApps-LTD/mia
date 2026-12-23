// SPDX-License-Identifier: AGPL-3.0-only

// Times show as UTC (P24.22) with the reader's own time on hover; the tests run in UTC so hover titles are stable.
process.env.TZ = "UTC";

import "@testing-library/jest-dom/vitest";
import { cleanup, configure } from "@testing-library/react";
import { afterAll, afterEach } from "vitest";

// findBy* and waitFor default to 1 s, which a lazy route's first render can exceed on a loaded host
// (P11 review r2); a wrong page still fails, only later.
configure({ asyncUtilTimeout: 10_000 });

// The browser stubs apply to jsdom files only; a `@vitest-environment node` file (the bundle check of
// source-marks-bundle.test.ts, P23.03) has no window.
if (typeof window !== "undefined") {
  // jsdom does not implement scrolling; the router restores scroll positions on navigation.
  window.scrollTo = () => undefined;
  // jsdom has no canvas; axe probes it for icon fonts and copes with null.
  HTMLCanvasElement.prototype.getContext = () => null;
  // Radix overlays and menus (P13.02) measure with ResizeObserver, capture the pointer and scroll the
  // highlighted item into view; jsdom implements none of them.
  class NoopResizeObserver {
    observe(): void {
      // jsdom has no layout, so nothing ever resizes
    }
    unobserve(): void {
      // nothing observed
    }
    disconnect(): void {
      // nothing observed
    }
  }
  window.ResizeObserver = NoopResizeObserver;
  Element.prototype.hasPointerCapture = () => false;
  Element.prototype.releasePointerCapture = () => undefined;
  Element.prototype.setPointerCapture = () => undefined;
  Element.prototype.scrollIntoView = () => undefined;
}

afterEach(() => {
  cleanup();
});

// A dismissed sonner toast removes itself 200 ms later on a plain timer that unmount does not clear. On a
// loaded host that timer could fire after the file's jsdom was torn down ("window is not defined", an
// unhandled error that fails the run), so the last one settles while the window still exists (P11 review r2).
afterAll(async () => {
  await new Promise((resolve) => setTimeout(resolve, 300));
});
