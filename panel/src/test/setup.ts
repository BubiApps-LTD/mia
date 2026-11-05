// SPDX-License-Identifier: AGPL-3.0-only

// Dates are shown in the reader's local time (P13.23); the tests read them in UTC so expectations are stable.
process.env.TZ = "UTC";

import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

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

afterEach(() => {
  cleanup();
});
