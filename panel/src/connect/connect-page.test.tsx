// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { createApiClient } from "@/api/client";
import { App } from "@/app";
import { createAppRouter } from "@/router";

const LINK = "link-0123456789abcdef";
const FORM = {
  connection_id: "conn-rc-a",
  display_name: "RevenueCat",
  source: "revenuecat",
  source_name: "RevenueCat",
  project_id: "prj-a",
  project_name: "Alpha",
  credential_set: false,
  expires_at: "2026-12-10T10:15:00Z",
  fields: [
    {
      name: "secret_key",
      title: "Secret API key (v2)",
      description: null,
      required: true,
      multiline: false,
      secret: true,
      options: null,
    },
  ],
};

function signedIn(authenticated: boolean, posted: unknown[] = [], form: unknown = FORM) {
  return createApiClient({
    baseUrl: "http://panel.test",
    fetch: async (input: RequestInfo | URL) => {
      const request = input instanceof Request ? input : new Request(input);
      const path = new URL(request.url).pathname;
      let body: unknown;
      let status = 200;
      if (path === "/api/auth/status") {
        body = { setup_required: false, authenticated, totp_enabled: false, csrf_token: "t" };
      } else if (path === `/api/connect/${LINK}` && !authenticated) {
        status = 401;
        body = { detail: "login required" };
      } else if (path === `/api/connect/${LINK}` && request.method === "GET") {
        body = form;
      } else if (path === `/api/connect/${LINK}` && request.method === "POST") {
        posted.push(await request.json());
        body = { outcome: "saved_and_tested", status: "active", reason: null, fix_url: null };
      } else {
        status = 404;
        body = { detail: "Not Found" };
      }
      return new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
      });
    },
  });
}

describe("single-use credential page (P16.11)", () => {
  it("asks a signed-out browser to sign in and never shows the form", async () => {
    const router = createAppRouter({ initialPath: `/connect/${LINK}` });
    render(<App router={router} client={signedIn(false)} />);

    expect(
      await screen.findByRole("heading", { level: 1, name: "Sign in to enter the key" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Enter the key" })).not.toBeInTheDocument();
    expect(screen.queryByText(/Secret API key/)).not.toBeInTheDocument();
  });

  it("saves the typed key once and shows only the outcome", async () => {
    const posted: unknown[] = [];
    const router = createAppRouter({ initialPath: `/connect/${LINK}` });
    render(<App router={router} client={signedIn(true, posted)} />);

    const input = await screen.findByLabelText(/Secret API key/);
    expect(input).toHaveAttribute("type", "password");
    fireEvent.change(input, { target: { value: "sk_typed_in_the_browser" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and test" }));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Saved and tested" }),
    ).toBeInTheDocument();
    expect(posted).toEqual([{ values: { secret_key: "sk_typed_in_the_browser" } }]);
    expect(screen.queryByText("sk_typed_in_the_browser")).not.toBeInTheDocument();
  });

  it("takes a multi-line key in a text area and a fixed choice from a list (P16 review r1)", async () => {
    const pem =
      "-----BEGIN PRIVATE KEY-----\nMIGTAgEAMBMG\nByqGSM49AgEG\n-----END PRIVATE KEY-----";
    const form = {
      ...FORM,
      fields: [
        {
          name: "private_key",
          title: "Private key (.p8)",
          description: null,
          required: true,
          multiline: true,
          secret: true,
          options: null,
        },
        {
          name: "export_type",
          title: "Export type",
          description: null,
          required: true,
          multiline: false,
          secret: false,
          options: ["s3", "gcs"],
        },
      ],
    };
    const posted: unknown[] = [];
    const router = createAppRouter({ initialPath: `/connect/${LINK}` });
    render(<App router={router} client={signedIn(true, posted, form)} />);

    const key = await screen.findByLabelText(/Private key/);
    expect(key.tagName).toBe("TEXTAREA");
    fireEvent.change(key, { target: { value: pem } });
    const choice = screen.getByLabelText(/Export type/);
    expect(choice.tagName).toBe("SELECT");
    expect(screen.getByRole("option", { name: "gcs" })).toBeInTheDocument();
    fireEvent.change(choice, { target: { value: "gcs" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and test" }));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Saved and tested" }),
    ).toBeInTheDocument();
    expect(posted).toEqual([{ values: { private_key: pem, export_type: "gcs" } }]);
  });
});
