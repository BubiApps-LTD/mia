// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { AppInfo } from "@/api/client";
import { AppIcon } from "@/projects/app-icon";
import { appIconPath } from "@/projects/overview-state";

const APP: AppInfo = {
  app_id: "a/1",
  name: "Snap Notes",
  platform: "ios",
  bundle_id: "com.acme.snap",
  package_name: null,
  apple_adam_id: null,
  connection_id: null,
};

describe("AppIcon (P13.09, ADR-0035)", () => {
  it("asks MIA for the stored icon, never a store host", () => {
    expect(appIconPath("p 1", "a/1")).toBe("/api/projects/p%201/apps/a%2F1/icon");
  });

  it("keeps the monogram when the icon endpoint answers 404", () => {
    const { container } = render(<AppIcon projectId="p-1" app={APP} />);
    const img = container.querySelector("img[data-app-icon]");
    expect(img).toHaveAttribute("src", "/api/projects/p-1/apps/a%2F1/icon");
    expect(img).toHaveAttribute("alt", "");
    expect(container.querySelector("[data-app-monogram]")).toHaveTextContent("SN");
    fireEvent.error(img as Element);
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("[data-app-monogram]")).toHaveTextContent("SN");
  });

  it("swaps the monogram for the icon once it loads", () => {
    const { container } = render(<AppIcon projectId="p-1" app={APP} size="sm" />);
    fireEvent.load(container.querySelector("img") as Element);
    expect(container.querySelector("[data-app-monogram]")).toBeNull();
    expect(container.querySelector("img")).toHaveClass("size-8");
  });
});
