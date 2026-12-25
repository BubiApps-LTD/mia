// SPDX-License-Identifier: AGPL-3.0-only

import type { AuthStatus, SetupState } from "@/api/client";
import { utcDay } from "@/lib/time";

/**
 * The nine steps of the first-launch wizard (docs/panel/panel.md#setup-wizard-first-launch). Since P13.22
 * the demo-or-your-apps choice comes right after the encryption key (V-13): demo data goes straight to
 * the agent step and creates no project of the owner's; "Set up my apps" goes on to the first project.
 * Since P24.11 (X-31) step 4 is agent-first: the human connects the agent and watches it do the steps MCP
 * already does; steps 5-7 stay reachable under "Set up by hand". Since P24.59 (INDIE-07) step 4 is the one
 * "Connect your agent"; step 8 is "Agent access": what keeps the agent connected after setup.
 */
export const STEPS = [
  "Welcome",
  "Admin password",
  "Encryption key",
  "Your agent sets up",
  "First project",
  "Sources",
  "GitHub",
  "Agent access",
  "Done",
] as const;

export type StepNumber = 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9;

/** A step's page heading where it differs from its short name in the stepper. */
export const STEP_HEADINGS: Partial<Record<StepNumber, string>> = {
  4: "Let your agent set up MIA",
  8: "Keep your agent connected",
};

/** The page heading of the two-factor sub-step of step 2 (U-16). */
export const TOTP_HEADING = "Secure your account";

/**
 * The grouped vertical stepper (ADR-0035, graft from direction A). P24.11 (X-31): agent-first order, the
 * human's server steps, then the agent's part, then the by-hand steps 5-7 last.
 */
export const STEP_GROUPS: readonly { label: string; steps: readonly StepNumber[] }[] = [
  { label: "Set up your server", steps: [1, 2, 3] },
  { label: "Let your agent do the rest", steps: [4, 8, 9] },
  { label: "Or set up by hand", steps: [5, 6, 7] },
];

/**
 * P24.36 (INDIE-12, OPS-15): the order the human sees. The `?step=` ids 1-9 stay (URLs, resumeStep, Finish
 * later); the agent path numbers its six steps 1-6 and the by-hand path its three 1-3, instead of step 4.
 */
export const AGENT_PATH: readonly StepNumber[] = [1, 2, 3, 4, 8, 9];
export const HAND_PATH: readonly StepNumber[] = [5, 6, 7];

/** A step's place on its path: `{ number: 5, of: 6, path: "agent" }` for step 8. */
export interface StepLabel {
  number: number;
  of: number;
  path: "agent" | "hand";
}

export function stepLabel(step: StepNumber): StepLabel {
  const hand = HAND_PATH.indexOf(step);
  if (hand >= 0) return { number: hand + 1, of: HAND_PATH.length, path: "hand" };
  return { number: AGENT_PATH.indexOf(step) + 1, of: AGENT_PATH.length, path: "agent" };
}

/** The header line above a step's heading: "MIA setup · Step 5 of 6" or "MIA setup · Set up by hand · 1 of 3". */
export function stepHeaderText(step: StepNumber): string {
  const { number, of, path } = stepLabel(step);
  return path === "agent"
    ? `MIA setup · Step ${String(number)} of ${String(of)}`
    : `MIA setup · Set up by hand · ${String(number)} of ${String(of)}`;
}

/** The Projects checklist's resume line: "Setup wizard: step 5 of 6, Agent access". */
export function resumeText(step: StepNumber): string {
  const { number, of, path } = stepLabel(step);
  const place =
    path === "agent"
      ? `step ${String(number)} of ${String(of)}`
      : `set up by hand, ${String(number)} of ${String(of)}`;
  return `Setup wizard: ${place}, ${STEPS[step - 1] ?? ""}`;
}

/** The sentence the owner gives the agent on step 4 (P24.11, copy-only). */
export const AGENT_SETUP_ASK = "Set up MIA for my apps.";

/** The command a local Claude Code or Codex runs for its auth header (P21.03, no token in it). */
export const HELPER_COMMAND = "docker exec mia agent-header";

/** The token-less Claude Code line of `mia.mcp.tokens.helper_client_snippets` for the panel's endpoint. */
export function helperClientLine(url: string): string {
  return `claude mcp add-json mia '{"type": "http", "url": ${JSON.stringify(url)}, "headersHelper": "${HELPER_COMMAND}"}'`;
}

/** The token-less Codex block of `mia.mcp.tokens.helper_client_snippets` for the panel's endpoint. */
export function helperCodexConfig(url: string): string {
  return `# ~/.codex/config.toml\n[mcp_servers.mia]\nurl = ${JSON.stringify(url)}\nhttp_headers_helper = ${JSON.stringify(HELPER_COMMAND)}`;
}

/** Whether the encryption key needs nothing more from the human: confirmed, or supplied by the owner. */
export function keyClosed(setup: SetupState): boolean {
  return !setup.master_key.generated || setup.master_key.downloaded_at !== null;
}

/** One line of step 4's progress list: a step the agent does over MCP (`setup_status`, P24.11). */
export interface AgentStep {
  id: string;
  label: string;
  /** What to ask the agent, in plain words. */
  ask: string;
  /** `not_needed`: the demo data brings its own projects, apps and sources. */
  state: "done" | "waiting" | "running" | "failed" | "not_needed";
  /** What was made, e.g. the project's name; source text, rendered escaped. */
  detail?: string | null;
}

/** The project steps after the mode: id, label, what to ask the agent. */
const PROJECT_STEPS = [
  ["first_project", "First project", "create a project for your app"],
  ["apps", "Apps", "add your iOS and Android apps"],
  ["sources", "Sources", "connect your sources. You type each key on a MIA page it opens for you"],
  ["repository", "Repository (optional)", "add your app's GitHub repository"],
] as const;

/**
 * The steps MCP already does (mode, demo load or first project, apps, sources, repository) with their
 * state, from the same setup state `setup_status` returns (`GET /api/setup`) and the first project's read:
 * `counts` are its apps, sources and repositories (null while unknown).
 */
export function agentSteps(
  setup: SetupState,
  projectName: string | null,
  counts: readonly (number | null)[],
): AgentStep[] {
  const demo = setup.mode === "demo";
  const made = setup.project_id !== null;
  const steps: AgentStep[] = [
    {
      id: "mode",
      label: "Your apps or the demo data",
      ask: "set up MIA for your apps, or to load the demo data",
      state: setup.mode === null ? "waiting" : "done",
    },
  ];
  if (demo) {
    const status = setup.demo.status;
    steps.push({
      id: "demo_load",
      label: "Demo data",
      ask: "load the demo data",
      state: status === "idle" ? "waiting" : status,
    });
  }
  PROJECT_STEPS.forEach(([id, label, ask], index) => {
    const count = index === 0 ? Number(made) : (counts[index - 1] ?? 0);
    steps.push({
      id,
      label,
      ask,
      // the demo brings its own projects, apps and sources
      state: demo ? "not_needed" : made && count > 0 ? "done" : "waiting",
      detail: !demo && index === 0 && made ? projectName : null,
    });
  });
  return steps;
}

/** Steps 5-7 set up the owner's own project; in demo mode the demo data brings its own projects and sources. */
export const DEMO_SKIPPED_STEPS: readonly StepNumber[] = [5, 6, 7];

/** Done's question before any data exists: a health check of what is connected (P13.27, R-23). */
export const HEALTH_QUESTION = "What's connected in MIA and how fresh is the data?";
/** Done's question once data exists on the connect path: the question the founder came for (R-23); the demo
 * path shows its starter questions instead (P22.08). */
export const FOUNDER_QUESTION =
  "Using MIA, compare ad spend with revenue after refunds per campaign for the last 30 days.";

/** A `?step=` value from the URL, or undefined when it is not a step number. */
export function parseStep(value: unknown): StepNumber | undefined {
  const n = typeof value === "number" ? value : typeof value === "string" ? Number(value) : NaN;
  return Number.isInteger(n) && n >= 1 && n <= STEPS.length ? (n as StepNumber) : undefined;
}

/** The furthest step the server's progress allows; the wizard resumes here after a reload. */
export function resumeStep(auth: AuthStatus, setup: SetupState | null): StepNumber {
  if (auth.setup_required || setup === null) return 1;
  if (setup.completed) return 9;
  if (setup.mode === "demo") return setup.demo.status === "done" ? 8 : 4;
  if (setup.mode === "connect") return setup.project_id === null ? 5 : 6;
  // no choice yet; an install from before P13.22 may already have its first project
  if (setup.project_id !== null) return 4;
  return setup.master_key.downloadable ? 3 : 4;
}

/** The step Back goes to: none on step 1 or on Done (P13.27, R-23), and demo mode skips the source steps. */
export function previousStep(step: StepNumber, demo: boolean): StepNumber | null {
  if (step === 1 || step === 9) return null;
  let previous = (step - 1) as StepNumber;
  while (demo && DEMO_SKIPPED_STEPS.includes(previous)) previous = (previous - 1) as StepNumber;
  return previous;
}

/** The step shown for a requested one: never past the furthest allowed step, never a skipped one. */
export function shownStep(
  requested: StepNumber | undefined,
  furthest: StepNumber,
  demo: boolean,
): StepNumber {
  if (requested === undefined || requested > furthest) return furthest;
  if (demo && DEMO_SKIPPED_STEPS.includes(requested))
    return furthest >= 8 ? 8 : (Math.min(furthest, 4) as StepNumber);
  return requested;
}

/** A `YYYY-MM-DD` UTC day as the panel writes days (`utcDay`, P24.23); null for anything else. */
function demoDay(day: string): string | null {
  return /^\d{4}-\d{2}-\d{2}$/.test(day) && !Number.isNaN(Date.parse(day)) ? utcDay(day) : null;
}

/**
 * The last day the demo covers as `demoWindowLabel` writes it ("2026-12-23"), the data-through day of
 * every demo source (P24.90); null before the first demo load fixed the window.
 */
export function demoWindowEnd(demo: { window_end?: string | null } | undefined): string | null {
  return demo?.window_end == null ? null : demoDay(demo.window_end);
}

/**
 * The dates the demo covers (P20.06), as the wizard's step 4, Done and the Data page show them:
 * "Demo data: 2025-12-21 – 2026-12-20 (UTC)"; null before the first demo load fixed the window.
 */
export function demoWindowLabel(
  demo: { window_start?: string | null; window_end?: string | null } | undefined,
): string | null {
  if (demo?.window_start == null || demo.window_end == null) return null;
  const start = demoDay(demo.window_start);
  const end = demoDay(demo.window_end);
  return start === null || end === null ? null : `Demo data: ${start} – ${end} (UTC)`;
}
