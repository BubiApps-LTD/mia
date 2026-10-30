// SPDX-License-Identifier: AGPL-3.0-only

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { App } from "./app";
import { createAppRouter } from "./router";

describe("panel shell", () => {
  it("renders the home route inside the router and query providers", async () => {
    const router = createAppRouter({ initialPath: "/" });
    render(<App router={router} />);

    expect(await screen.findByRole("heading", { level: 1, name: "MIA" })).toBeInTheDocument();
    expect(screen.getByRole("main")).toBeInTheDocument();
  });

  it("renders a not-found page for unknown routes", async () => {
    const router = createAppRouter({ initialPath: "/does-not-exist" });
    render(<App router={router} />);

    expect(
      await screen.findByRole("heading", { level: 1, name: "Page not found" }),
    ).toBeInTheDocument();
  });
});
