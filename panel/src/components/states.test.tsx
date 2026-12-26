// SPDX-License-Identifier: AGPL-3.0-only

import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";

import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterProvider,
} from "@tanstack/react-router";
import {
  act,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { PlugIcon } from "lucide-react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/api/client";
import {
  CONFIRMATIONS,
  confirmationFor,
  NAVIGATION_GRACE_MS,
  showConfirmation,
  TOAST_DURATION_MS,
  TOAST_POSITION,
} from "@/api/confirmations";
import { EmptyState, ErrorState, LoadingState, QueryFallback } from "@/components/states";
import {
  AlertDialog,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { Sheet, SheetContent, SheetDescription, SheetTitle } from "@/components/ui/sheet";
import { Toaster } from "@/components/ui/sonner";
import { HealthBadge } from "@/connections/parts";

const SYNCED = {
  activity: "idle",
  has_data: true,
  feeds_total: 1,
  feeds_done: 1,
  feeds_failed: 0,
  feeds_retrying: 0,
  feeds_attention: 0,
  awaiting_publish: false,
  next_run_at: null,
  covered_through: null,
  can_sync_now: true,
} as const;
import { SKELETON_DELAY_MS, useDelayedFlag } from "@/hooks/use-delayed-flag";
import {
  DIALOG_MOTION,
  OVERLAY_MOTION,
  SHEET_MOTION,
  STATUS_SWAP_MOTION,
  stepMotion,
  useDirection,
  useJustChanged,
} from "@/lib/motion";
import { RootLayout } from "@/routes/root";
import { expectAccessible } from "@/test/axe";
import { BUTTON_BASE_CLASS, BUTTON_VARIANT_CLASSES } from "@/theme/controls";

// P13.13: shared empty/loading (skeleton after 300 ms)/error patterns and toasts on every page; motion
// per the design spec (dialogs, sheet, stepper, status change) with a prefers-reduced-motion fallback.

const ROOT = process.cwd();
const SRC = resolve(ROOT, "src");

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sourceFiles(path);
    return /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) ? [path] : [];
  });
}

afterEach(() => {
  vi.useRealTimers();
});

describe("loading: a skeleton only after 300 ms", () => {
  it("shows nothing first, then a labelled skeleton", () => {
    vi.useFakeTimers();
    render(<LoadingState label="connections" />);
    expect(screen.queryByRole("status")).toBeNull();
    act(() => {
      vi.advanceTimersByTime(SKELETON_DELAY_MS - 1);
    });
    expect(screen.queryByRole("status")).toBeNull();
    act(() => {
      vi.advanceTimersByTime(1);
    });
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("Loading connections…");
    expect(status.querySelectorAll('[data-slot="skeleton"]').length).toBe(3);
  });

  it("never flashes when the answer comes before 300 ms, and restarts the wait", () => {
    vi.useFakeTimers();
    const { result, rerender } = renderHook(({ on }) => useDelayedFlag(on), {
      initialProps: { on: true },
    });
    act(() => {
      vi.advanceTimersByTime(200);
    });
    rerender({ on: false });
    act(() => {
      vi.advanceTimersByTime(500);
    });
    expect(result.current).toBe(false);
    rerender({ on: true });
    expect(result.current).toBe(false);
    act(() => {
      vi.advanceTimersByTime(SKELETON_DELAY_MS);
    });
    expect(result.current).toBe(true);
  });

  it("draws layout-shaped skeletons (cards, detail)", () => {
    vi.useFakeTimers();
    render(
      <>
        <LoadingState label="projects" shape="cards" count={3} />
        <LoadingState label="the project" shape="detail" count={2} />
      </>,
    );
    act(() => {
      vi.advanceTimersByTime(SKELETON_DELAY_MS);
    });
    const [cards, detail] = screen.getAllByRole("status");
    expect(cards?.querySelector(".grid")).not.toBeNull();
    expect(detail?.querySelectorAll('[data-slot="skeleton"]').length).toBe(4);
  });
});

/** Renders a node inside a router: the error state links to the server logs (P24.48). */
async function renderRouted(node: ReactNode) {
  const root = createRootRoute({ component: () => node });
  const router = createRouter({
    routeTree: root,
    history: createMemoryHistory({ initialEntries: ["/"] }),
  });
  const result = render(<RouterProvider router={router} />);
  await screen.findByRole("alert");
  return result;
}

describe("error and empty states", () => {
  it("an error says what happened and retries", async () => {
    const refetch = vi.fn();
    await renderRouted(
      <QueryFallback
        query={{
          data: undefined,
          error: new Error("The connections are not available."),
          isError: true,
          fetchStatus: "idle",
          refetch,
        }}
        label="connections"
      />,
    );
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Couldn't load connections");
    expect(alert).toHaveTextContent("The connections are not available.");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(refetch).toHaveBeenCalledOnce();
    await expectAccessible();
  });

  it("says the server did not answer for a network failure, never the browser's 'Failed to fetch' (P24.35)", async () => {
    await renderRouted(
      <QueryFallback
        query={{
          data: undefined,
          error: new TypeError("Failed to fetch"),
          isError: true,
          fetchStatus: "idle",
          refetch: vi.fn(),
        }}
        label="connections"
      />,
    );
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Couldn't load connections");
    expect(alert).toHaveTextContent("The MIA server did not answer.");
    expect(alert).not.toHaveTextContent("Failed to fetch");
  });

  // P24.48 (OPS-06, XF-04): every failed read shows when it failed, Retry and the server's error lines
  it("a failed read shows its time, Retry and a link to the server's error logs", async () => {
    await renderRouted(
      <QueryFallback
        query={{
          data: undefined,
          error: new TypeError("Failed to fetch"),
          errorUpdatedAt: Date.parse("2026-12-21T14:11:00Z"),
          isError: true,
          fetchStatus: "idle",
          refetch: vi.fn(),
        }}
        label="connections"
      />,
    );
    const alert = await screen.findByRole("alert");
    const time = alert.querySelector("time");
    expect(time).toHaveAttribute("dateTime", "2026-12-21T14:11:00.000Z");
    expect(alert).toHaveTextContent("Failed at 2026-12-21 14:11 UTC");
    expect(within(alert).getByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(within(alert).getByRole("link", { name: "Server logs (errors)" })).toHaveAttribute(
      "href",
      "/settings/logs?level=ERROR",
    );
    expect(alert).not.toHaveTextContent("Failed to fetch");
  });

  it("shows nothing once data is there or while the query is switched off", () => {
    const base = { error: null, isError: false, refetch: vi.fn() } as const;
    const { container } = render(
      <>
        <QueryFallback query={{ ...base, data: [], fetchStatus: "idle" }} label="a" />
        <QueryFallback query={{ ...base, data: undefined, fetchStatus: "idle" }} label="b" />
      </>,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("an empty state has an icon tile, a title, a sentence and its next steps, the agent line first", async () => {
    render(
      <EmptyState
        icon={PlugIcon}
        title="No connections yet"
        ask="Ask your agent to connect your first source."
        steps={[<button key="c">Connect</button>]}
      >
        Connect a source to start pulling its data.
      </EmptyState>,
    );
    expect(screen.getByText("No connections yet")).toBeInTheDocument();
    expect(screen.getAllByRole("button")).toHaveLength(1);
    expect(document.querySelector('[data-state="empty"] [data-slot="empty-icon"]')).not.toBeNull();
    const steps = within(screen.getByRole("list", { name: "Next steps" })).getAllByRole("listitem");
    expect(steps.map((s) => s.textContent)).toEqual([
      "Ask your agent to connect your first source.",
      "Connect",
    ]);
    await expectAccessible();
  });

  it("a compact empty state has no icon tile", () => {
    render(
      <EmptyState
        compact
        icon={PlugIcon}
        title="No apps yet"
        ask="Ask your agent to add this project's apps."
        steps={[
          <a key="a" href="#apps">
            Add app
          </a>,
          <a key="b" href="#help">
            Help
          </a>,
        ]}
      />,
    );
    expect(document.querySelector('[data-slot="empty-icon"]')).toBeNull();
    expect(screen.getAllByRole("listitem")).toHaveLength(3);
  });

  it("ErrorState without a retry has no button", () => {
    render(<ErrorState title="Couldn't load logs" message="Down." />);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("every page uses the shared states: no bare error line, no blank or plain-text loading", () => {
    const offenders: string[] = [];
    for (const file of sourceFiles(SRC)) {
      const text = readFileSync(file, "utf8");
      const rel = relative(SRC, file);
      if (/\.isError\)? (?:\? |return )<ErrorText>/.test(text))
        offenders.push(`${rel}: query error as ErrorText`);
      if (/>Loading[^<]*…<\/p>/.test(text)) offenders.push(`${rel}: plain "Loading…" text`);
      if (/<p[^>]*>Loading the /.test(text)) offenders.push(`${rel}: plain loading paragraph`);
    }
    expect(offenders).toEqual([]);
  });
});

describe("toasts confirm what the user just did", () => {
  const paths = (
    JSON.parse(readFileSync(resolve(ROOT, "openapi.json"), "utf8")) as {
      paths: Record<string, Record<string, unknown>>;
    }
  ).paths;
  const writes = Object.entries(paths).flatMap(([path, ops]) =>
    Object.keys(ops)
      .filter((m) => ["post", "put", "patch", "delete"].includes(m))
      .map((m) => `${m.toUpperCase()} ${path}`),
  );

  it("names a confirmation (or an in-place result) for every state-changing endpoint", () => {
    expect(writes.length).toBeGreaterThan(40);
    expect(writes.filter((w) => !(w in CONFIRMATIONS))).toEqual([]);
    expect(Object.keys(CONFIRMATIONS).filter((k) => !writes.includes(k))).toEqual([]);
  });

  it("never toasts a read or a failure", () => {
    expect(confirmationFor("GET", "/api/projects", true)).toBeNull();
    expect(confirmationFor("POST", "/api/projects", false)).toBeNull();
    expect(confirmationFor("POST", "/api/projects", true)).toBe("Project created");
    expect(confirmationFor("POST", "/api/data/sql", true)).toBeNull();
  });

  it("toasts a successful request, top-right for 4 s, and stays quiet on a refusal", async () => {
    let ok = true;
    const client = createApiClient({
      baseUrl: "http://panel.test",
      fetch: () =>
        Promise.resolve(
          ok
            ? Response.json({ project_id: "p-1", name: "Snap Notes" }, { status: 201 })
            : Response.json({ detail: "A project with this name exists." }, { status: 409 }),
        ),
    });
    render(<Toaster position={TOAST_POSITION} duration={TOAST_DURATION_MS} />);
    ok = false;
    await act(() => client.POST("/api/projects", { body: { name: "Snap Notes", aliases: [] } }));
    ok = true;
    await act(() => client.POST("/api/projects", { body: { name: "Snap Notes", aliases: [] } }));
    expect(await screen.findByText("Project created")).toBeInTheDocument();
    expect(screen.getAllByText("Project created")).toHaveLength(1);
    const toaster = document.querySelector("[data-sonner-toaster]");
    // P13.28 (R-14): top-right, clear of sticky footers and the tile grid it used to cover
    expect(toaster).toHaveAttribute("data-y-position", "top");
    expect(toaster).toHaveAttribute("data-x-position", "right");
    expect(TOAST_DURATION_MS).toBe(4000);
  });

  it("the document root mounts the one toast region on every page", async () => {
    const root = createRootRoute({ component: RootLayout });
    const page = createRoute({
      getParentRoute: () => root,
      path: "/",
      component: () => <h1>Page</h1>,
    });
    const router = createRouter({
      routeTree: root.addChildren([page]),
      history: createMemoryHistory({ initialEntries: ["/"] }),
    });
    render(<RouterProvider router={router} />);
    await screen.findByRole("heading", { name: "Page" });
    await waitFor(() => {
      expect(document.querySelectorAll("section[aria-label^='Notifications']")).toHaveLength(1);
    });
  });
});

// P13.22 (V-21): toasts outlived their step and stacked into blank cards.
describe("one toast at a time, gone with the screen it belongs to", () => {
  function renderRoot() {
    const root = createRootRoute({ component: RootLayout });
    const pages = ["/", "/next", "/last"].map((path) =>
      createRoute({
        getParentRoute: () => root,
        path,
        component: () => <h1>{`Page ${path}`}</h1>,
      }),
    );
    const router = createRouter({
      routeTree: root.addChildren(pages),
      history: createMemoryHistory({ initialEntries: ["/"] }),
    });
    render(<RouterProvider router={router} />);
    return router;
  }

  const toasts = () => document.querySelectorAll("[data-sonner-toast]:not([data-removed='true'])");

  it("shows at most one confirmation and collapses a repeated one", async () => {
    renderRoot();
    await screen.findByRole("heading", { name: "Page /" });
    act(() => {
      showConfirmation("App added");
    });
    expect(await screen.findByText("App added")).toBeInTheDocument();
    act(() => {
      showConfirmation("App added");
    });
    act(() => {
      showConfirmation("Connection saved");
    });
    expect(await screen.findByText("Connection saved")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByText("App added")).toBeNull();
    });
    expect(toasts()).toHaveLength(1);
  });

  it("dismisses the toasts of the screen left on a route or step change, not the one that navigated", async () => {
    const router = renderRoot();
    await screen.findByRole("heading", { name: "Page /" });
    const now = vi.spyOn(Date, "now").mockReturnValue(10_000);
    act(() => {
      showConfirmation("App added");
    });
    expect(await screen.findByText("App added")).toBeInTheDocument();
    // the request that caused a navigation: its toast survives the change it caused
    now.mockReturnValue(10_000 + NAVIGATION_GRACE_MS - 1);
    act(() => {
      router.history.push("/next");
    });
    await screen.findByRole("heading", { name: "Page /next" });
    expect(screen.getByText("App added")).toBeInTheDocument();
    // later the owner moves on (another route, or the wizard's ?step=): the toast goes with the screen
    now.mockReturnValue(10_000 + NAVIGATION_GRACE_MS + 1);
    act(() => {
      router.history.push("/last?step=2");
    });
    await screen.findByRole("heading", { name: "Page /last" });
    await waitFor(() => {
      expect(screen.queryByText("App added")).toBeNull();
    });
  });
});

// P13.28 (R-14): a toast of the step before sat over a dialog opened right after it for up to 4 s.
describe("a dialog opening dismisses the toast of the step before", () => {
  it("the document root draws the one toast region top-right", async () => {
    const root = createRootRoute({ component: RootLayout });
    const page = createRoute({
      getParentRoute: () => root,
      path: "/",
      component: () => <h1>Page</h1>,
    });
    const router = createRouter({
      routeTree: root.addChildren([page]),
      history: createMemoryHistory({ initialEntries: ["/"] }),
    });
    render(<RouterProvider router={router} />);
    await screen.findByRole("heading", { name: "Page" });
    act(() => {
      showConfirmation("App added");
    });
    await screen.findByText("App added");
    const toaster = document.querySelector("[data-sonner-toaster]");
    expect(toaster).toHaveAttribute("data-y-position", "top");
    expect(toaster).toHaveAttribute("data-x-position", "right");
    // P13.32: below the header bar (56 px in the shell, shorter on setup), on desktop and on a phone
    const style = (toaster as HTMLElement).style;
    expect(style.getPropertyValue("--offset-top")).toBe("72px");
    expect(style.getPropertyValue("--mobile-offset-top")).toBe("72px");
  });

  for (const kind of ["dialog", "alert dialog"] as const) {
    it(`dismisses the toast when a ${kind} opens, and not while it stays closed`, async () => {
      function Harness({ open }: { open: boolean }) {
        return (
          <>
            <Toaster position={TOAST_POSITION} duration={TOAST_DURATION_MS} />
            {kind === "dialog" ? (
              <Dialog open={open}>
                <DialogContent>
                  <DialogTitle>Connect Adjust</DialogTitle>
                  <DialogDescription>Paste the key.</DialogDescription>
                </DialogContent>
              </Dialog>
            ) : (
              <AlertDialog open={open}>
                <AlertDialogContent>
                  <AlertDialogTitle>Disconnect Adjust?</AlertDialogTitle>
                  <AlertDialogDescription>MIA stops syncing it.</AlertDialogDescription>
                </AlertDialogContent>
              </AlertDialog>
            )}
          </>
        );
      }
      const view = render(<Harness open={false} />);
      act(() => {
        showConfirmation("Added to the project");
      });
      expect(await screen.findByText("Added to the project")).toBeInTheDocument();
      // a closed dialog in the tree leaves the toast alone
      await act(() => new Promise((done) => setTimeout(done, 50)));
      expect(screen.getByText("Added to the project")).toBeInTheDocument();
      view.rerender(<Harness open />);
      await screen.findByRole(kind === "dialog" ? "dialog" : "alertdialog");
      await waitFor(() => {
        expect(screen.queryByText("Added to the project")).toBeNull();
      });
    });
  }
});

describe("motion per the design spec", () => {
  it("dialogs: overlay fades 150 ms; content fades and scales 0.98 → 1 over 180 ms, exits in 120 ms", () => {
    expect(OVERLAY_MOTION).toContain("data-[state=open]:duration-150");
    for (const cls of [
      "data-[state=open]:zoom-in-98",
      "data-[state=open]:duration-180",
      "data-[state=closed]:zoom-out-98",
      "data-[state=closed]:duration-120",
      "ease-[cubic-bezier(0.16,1,0.3,1)]",
    ]) {
      expect(DIALOG_MOTION).toContain(cls);
    }
    render(
      <Dialog open>
        <DialogContent>
          <DialogTitle>Connect RevenueCat</DialogTitle>
          <DialogDescription>Paste the key.</DialogDescription>
        </DialogContent>
      </Dialog>,
    );
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveClass("data-[state=open]:zoom-in-98", "data-[state=open]:duration-180");
    expect(document.querySelector('[data-slot="dialog-overlay"]')).toHaveClass(
      "data-[state=open]:duration-150",
    );
  });

  it("sheet: slides in over 240 ms with the same curve", () => {
    expect(SHEET_MOTION).toContain("data-[state=open]:duration-240");
    render(
      <Sheet open>
        <SheetContent>
          <SheetTitle>Menu</SheetTitle>
          <SheetDescription>Pages</SheetDescription>
        </SheetContent>
      </Sheet>,
    );
    expect(screen.getByRole("dialog")).toHaveClass(
      "data-[state=open]:duration-240",
      "data-[state=open]:slide-in-from-right",
    );
  });

  it("stepper: content slides 8 px in the direction of travel; Back slides the other way", () => {
    expect(stepMotion("forward")).toContain("slide-in-from-right-2");
    expect(stepMotion("back")).toContain("slide-in-from-left-2");
    const { result, rerender } = renderHook(({ step }) => useDirection(step), {
      initialProps: { step: 3 },
    });
    expect(result.current).toBe("forward");
    rerender({ step: 4 });
    expect(result.current).toBe("forward");
    rerender({ step: 2 });
    expect(result.current).toBe("back");
    const wizard = readFileSync(join(SRC, "setup", "wizard.tsx"), "utf8");
    expect(wizard).toContain("stepMotion(direction)");
    expect(wizard).toContain("CHECK_DRAW_CLASS");
  });

  it("status change: the badge cross-fades in; the tile pulses once for 600 ms", () => {
    const { rerender } = render(
      <HealthBadge
        connection={{
          status: "untested",
          expires_at: null,
          credential_set: true,
          needs_sign_in: false,
          demo: false,
          sync: SYNCED,
        }}
      />,
    );
    const before = document.querySelector("[data-health]");
    expect(before).toHaveAttribute("data-health", "untested");
    for (const cls of STATUS_SWAP_MOTION.split(" ")) expect(before).toHaveClass(cls);
    rerender(
      <HealthBadge
        connection={{
          status: "ok",
          expires_at: null,
          credential_set: true,
          needs_sign_in: false,
          demo: false,
          sync: SYNCED,
        }}
      />,
    );
    const after = document.querySelector("[data-health]");
    expect(after).toHaveAttribute("data-health", "data");
    // a new element: the cross-fade replays on the change
    expect(after).not.toBe(before);

    vi.useFakeTimers();
    const pulse = renderHook(({ v }) => useJustChanged(v), { initialProps: { v: "Testing" } });
    expect(pulse.result.current).toBe(false);
    pulse.rerender({ v: "Connected" });
    expect(pulse.result.current).toBe(true);
    act(() => {
      vi.advanceTimersByTime(600);
    });
    expect(pulse.result.current).toBe(false);
  });

  it("buttons: 120 ms colour transitions; the press scale on primary only, never under reduced motion", () => {
    expect(BUTTON_BASE_CLASS).toContain("duration-120");
    expect(BUTTON_VARIANT_CLASSES.default).toContain("motion-safe:active:scale-[0.98]");
    for (const [name, cls] of Object.entries(BUTTON_VARIANT_CLASSES)) {
      if (name !== "default") expect(cls, name).not.toContain("scale-");
    }
  });
});

describe("prefers-reduced-motion fallback", () => {
  const css = readFileSync(join(SRC, "index.css"), "utf8");
  const reduced = (() => {
    const start = css.indexOf("@media (prefers-reduced-motion: reduce)");
    expect(start).toBeGreaterThan(-1);
    let depth = 0;
    for (let i = css.indexOf("{", start); i < css.length; i++) {
      if (css[i] === "{") depth++;
      if (css[i] === "}" && --depth === 0) return css.slice(start, i + 1);
    }
    return "";
  })();

  it("drops every transform and keeps a 100 ms opacity change only", () => {
    for (const v of [
      "--tw-enter-scale: 1",
      "--tw-exit-scale: 1",
      "--tw-enter-translate-x: 0",
      "--tw-enter-translate-y: 0",
      "--tw-exit-translate-x: 0",
      "--tw-exit-translate-y: 0",
      "--tw-enter-rotate: 0",
      "--tw-exit-rotate: 0",
    ]) {
      expect(reduced).toContain(`${v} !important;`);
    }
    expect(reduced).toContain("--tw-animation-duration: 100ms !important;");
    expect(reduced).toContain("transition-duration: 100ms !important;");
    // the enter/exit keyframes keep their opacity variable, so the change stays visible as a fade
    expect(reduced).not.toContain("--tw-enter-opacity");
  });

  it("stops looping motion and runs the drawn and pulsed motion only without the preference", () => {
    for (const cls of [".animate-spin", ".animate-pulse"]) expect(reduced).toContain(cls);
    expect(reduced).toContain("animation: none !important;");
    const safe = css.slice(css.indexOf("@media (prefers-reduced-motion: no-preference)"));
    expect(safe).toContain(".motion-check-draw");
    expect(safe).toContain(".motion-status-pulse");
  });

  it("no component scales or slides outside the motion constants (all covered by the fallback)", () => {
    const offenders: string[] = [];
    for (const file of sourceFiles(SRC)) {
      const text = readFileSync(file, "utf8");
      // a press or hover scale must be motion-safe; the fallback cannot reach a static transform
      for (const m of text.matchAll(/(?<![\w:-])(?:active|hover):scale-/g)) {
        offenders.push(`${relative(SRC, file)}: ${m[0]}`);
      }
    }
    expect(offenders).toEqual([]);
  });
});
