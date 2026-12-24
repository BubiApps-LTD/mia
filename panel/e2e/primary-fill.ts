// SPDX-License-Identifier: AGPL-3.0-only

import type { Page } from "@playwright/test";

/**
 * P24.67 (ADR-0057): brass fills only what the owner acts on. The visible elements whose computed
 * background colour, or all four border colours, equal the resolved `--primary`, and that are not an
 * action at rest (a button or link without a pressed, current or selected state) or a checked switch,
 * checkbox or radio. One line each (tag, text, classes); an empty list passes.
 */
export async function primaryMarksOutsideActions(page: Page): Promise<string[]> {
  // The page's globals are reached through globalThis: this file is type-checked without the DOM library.
  return page.evaluate(() => {
    interface Style {
      backgroundColor: string;
      borderTopColor: string;
      borderRightColor: string;
      borderBottomColor: string;
      borderLeftColor: string;
      borderTopWidth: string;
      borderRightWidth: string;
      borderBottomWidth: string;
      borderLeftWidth: string;
    }
    interface El {
      tagName: string;
      className: unknown;
      textContent: string | null;
      style: { backgroundColor: string };
      getAttribute: (name: string) => string | null;
      matches: (selector: string) => boolean;
      checkVisibility: (options: Record<string, boolean>) => boolean;
      getBoundingClientRect: () => { width: number; height: number };
      remove: () => void;
    }
    const g = globalThis as unknown as {
      document: {
        body: { appendChild: (el: El) => void };
        createElement: (tag: string) => El;
        querySelectorAll: (selector: string) => Iterable<El>;
      };
      getComputedStyle: (el: El) => Style;
    };
    const probe = g.document.createElement("span");
    probe.style.backgroundColor = "var(--primary)";
    g.document.body.appendChild(probe);
    const primary = g.getComputedStyle(probe).backgroundColor;
    probe.remove();

    const ACTION = new Set(["BUTTON", "A", "SUMMARY"]);
    const ACTION_ROLES = new Set(["button", "link", "menuitem", "tab"]);
    const stated = (el: El) =>
      el.getAttribute("aria-pressed") === "true" ||
      (el.getAttribute("aria-current") ?? "false") !== "false" ||
      el.getAttribute("aria-selected") === "true";
    const isAction = (el: El) =>
      ACTION.has(el.tagName) || ACTION_ROLES.has(el.getAttribute("role") ?? "");
    // a checked switch or checkbox (Radix), or a checked native checkbox or radio (index.css)
    const checkedControl = (el: El) =>
      el.matches('input[type="checkbox"]:checked, input[type="radio"]:checked') ||
      (["switch", "checkbox"].includes(el.getAttribute("role") ?? "") &&
        (el.getAttribute("aria-checked") === "true" ||
          el.getAttribute("data-state") === "checked"));

    const found: string[] = [];
    for (const el of g.document.querySelectorAll("body *")) {
      const box = el.getBoundingClientRect();
      if (box.width === 0 || box.height === 0) continue;
      if (!el.checkVisibility({ visibilityProperty: true, opacityProperty: true })) continue;
      const s = g.getComputedStyle(el);
      const filled = s.backgroundColor === primary;
      const framed =
        [s.borderTopColor, s.borderRightColor, s.borderBottomColor, s.borderLeftColor].every(
          (c) => c === primary,
        ) &&
        [s.borderTopWidth, s.borderRightWidth, s.borderBottomWidth, s.borderLeftWidth].every(
          (w) => w !== "0px",
        );
      if (!filled && !framed) continue;
      if (isAction(el) && !stated(el)) continue;
      if (checkedControl(el)) continue;
      const text = (el.textContent ?? "").trim().replace(/\s+/g, " ").slice(0, 40);
      const classes = typeof el.className === "string" ? el.className : "";
      found.push(`${el.tagName.toLowerCase()} "${text}" ${filled ? "fill" : "border"} ${classes}`);
    }
    return found;
  });
}
