// SPDX-License-Identifier: AGPL-3.0-only

import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// jsdom does not implement scrolling; the router restores scroll positions on navigation.
window.scrollTo = () => undefined;
// jsdom has no canvas; axe probes it for icon fonts and copes with null.
HTMLCanvasElement.prototype.getContext = () => null;

afterEach(() => {
  cleanup();
});
