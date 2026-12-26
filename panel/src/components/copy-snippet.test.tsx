// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CopySnippet } from "@/components/copy-snippet";

const COMMAND = `claude mcp add-json mia '{"type": "http", "url": "http://127.0.0.1:8790/mcp", "headersHelper": "docker exec mia agent-header"}'`;
const TOKEN = `mia_tok_${"aB3-_x9Zq".repeat(4)}Kp7Qr0w`;

let copied: string[] = [];

beforeEach(() => {
  copied = [];
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: {
      writeText: vi.fn((text: string) => {
        copied.push(text);
        return Promise.resolve();
      }),
    },
  });
});

describe("CopySnippet (P24.63)", () => {
  it("wraps a command at separators, never inside a word, with Copy above the box", async () => {
    render(<CopySnippet kind="command" label="Claude Code command" text={COMMAND} />);
    const box = screen.getByRole("region", { name: "Claude Code command" });
    expect(box.tagName).toBe("PRE");
    expect(box).toHaveAttribute("tabindex", "0");
    expect(box).toHaveAttribute("data-copy-snippet", "command");
    expect(box.textContent).toBe(COMMAND);
    expect(box.querySelectorAll("wbr").length).toBeGreaterThan(0);
    expect(box).toHaveClass("whitespace-pre-wrap", "break-words");
    expect(box).not.toHaveClass("break-all");
    expect(box).not.toHaveClass("overflow-x-auto");
    // a key such as headersHelper stays one text node, so it is never broken
    expect([...box.childNodes].some((n) => n.textContent?.includes("headersHelper"))).toBe(true);

    const copy = screen.getByRole("button", { name: "Copy Claude Code command" });
    expect(copy.compareDocumentPosition(box) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(copy);
    await waitFor(() => {
      expect(copied).toEqual([COMMAND]);
    });
    expect(screen.getByRole("status")).toHaveTextContent("Claude Code command copied");
  });

  it("wraps a token anywhere, with no break hints and no sideways scroll", async () => {
    expect(TOKEN).toHaveLength(8 + 43);
    render(<CopySnippet kind="secret" label="Your new token" text={TOKEN} />);
    const box = screen.getByRole("region", { name: "Your new token" });
    expect(box).toHaveAttribute("data-copy-snippet", "secret");
    expect(box.textContent).toBe(TOKEN);
    expect(box).toHaveClass("break-all", "whitespace-pre-wrap");
    expect(box).not.toHaveClass("overflow-x-auto");
    expect(box.querySelector("wbr")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Copy Your new token" }));
    await waitFor(() => {
      expect(copied).toEqual([TOKEN]);
    });
    // the status names the label, never the token (U-08)
    expect(screen.getByRole("status")).toHaveTextContent("Your new token copied");
    expect(screen.getByRole("status").textContent).not.toContain(TOKEN);
  });

  it("cannot copy a snippet that still holds the token placeholder", () => {
    render(
      <CopySnippet
        kind="config"
        label="Codex config"
        text={'[mcp_servers.mia]\nbearer_token = "YOUR_MIA_TOKEN"'}
      />,
    );
    const copy = screen.getByRole("button", { name: "Copy Codex config" });
    expect(copy).toBeDisabled();
    expect(copy).toHaveAccessibleDescription("Create a token above first.");
  });

  it("renders agent text literally, never as markup (S-08)", () => {
    render(<CopySnippet kind="command" label="Text for your agent" text="<b>x</b>" />);
    const box = screen.getByRole("region", { name: "Text for your agent" });
    expect(box.textContent).toBe("<b>x</b>");
    expect(box.querySelector("b")).toBeNull();
  });
});
