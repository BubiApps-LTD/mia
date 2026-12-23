// SPDX-License-Identifier: AGPL-3.0-only

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { SyncInfo } from "@/api/client";
import { PublishBanner } from "@/components/publish-banner";
import { dataState, firstSyncText, PUBLISH_REASON_TEXT } from "@/connections/state";
import { expectAccessible } from "@/test/axe";
import { PUBLISH_FAILING, PUBLISHING_OK } from "@/test/warehouse";

const SYNCED: SyncInfo = {
  activity: "idle",
  has_data: false,
  awaiting_publish: true,
  feeds_total: 2,
  feeds_done: 2,
  feeds_failed: 0,
  feeds_retrying: 0,
  feeds_attention: 0,
  next_run_at: null,
  covered_through: null,
  can_sync_now: true,
};

describe("publish banner (P11.50)", () => {
  it("names when publishing stopped, why and what agents see; axe clean", async () => {
    render(<PublishBanner warehouse={PUBLISH_FAILING} />);
    const banner = screen.getByRole("alert");
    expect(banner).toHaveTextContent(
      /New data has not been published since .+: too many open files\. Agents see data as of .+\./,
    );
    const times = banner.querySelectorAll("time");
    expect([...times].map((t) => t.getAttribute("datetime"))).toEqual([
      "2026-11-26T00:40:31Z",
      "2026-11-26T00:22:45Z",
    ]);
    // P24.22: the UTC time on screen, the reader's time on hover (the test runs at TZ=UTC)
    expect([...times].map((t) => t.textContent)).toEqual([
      "2026-11-26 00:40 UTC",
      "2026-11-26 00:22 UTC",
    ]);
    expect([...times].map((t) => t.getAttribute("title"))).toEqual([
      "Your time: 2026-11-26 00:40 GMT",
      "Your time: 2026-11-26 00:22 GMT",
    ]);
    // the stored, redacted error text sits behind a disclosure (S-01)
    expect(screen.getByText("Error details")).toBeInTheDocument();
    expect(banner).toHaveTextContent("Too many open files");
    await expectAccessible();
  });

  it("says when agents see no data yet", () => {
    render(
      <PublishBanner
        warehouse={{ ...PUBLISH_FAILING, generation: null, published_at: null, error: null }}
      />,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("Agents see no data yet.");
    expect(screen.queryByText("Error details")).toBeNull();
  });

  it("renders nothing while publishing works or before the state loaded", () => {
    const { container, rerender } = render(<PublishBanner warehouse={PUBLISHING_OK} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<PublishBanner warehouse={undefined} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("has words for every classified reason", () => {
    expect(Object.keys(PUBLISH_REASON_TEXT).sort()).toEqual([
      "disk_full",
      "model_error",
      "open_file_limit",
      "other",
    ]);
  });
});

describe("Synced, not yet published (P11.50)", () => {
  it("reads Synced, not yet published until a publish holds the connection's data", () => {
    expect(dataState(SYNCED)).toEqual({ kind: "unpublished", text: "Synced, not yet published" });
    expect(firstSyncText(SYNCED)).toBe("Its data has synced and is not published to agents yet.");
    const published = { ...SYNCED, has_data: true, awaiting_publish: false };
    expect(dataState(published)).toEqual({ kind: "data", text: "Data available" });
  });
});
