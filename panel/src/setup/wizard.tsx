// SPDX-License-Identifier: AGPL-3.0-only

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useSearch } from "@tanstack/react-router";
import {
  CheckIcon,
  ChevronDownIcon,
  CircleCheckIcon,
  CircleIcon,
  Loader2Icon,
  MinusIcon,
} from "lucide-react";
import { type ReactNode, type SyntheticEvent, useEffect, useId, useRef, useState } from "react";

import {
  type AuthStatus,
  type ConnectionSummary,
  type McpIssuedToken,
  type ProjectDetail,
  type SetupState,
  setCsrfToken,
  type TotpEnrollmentInfo,
} from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import {
  AUTH_QUERY_KEY,
  MCP_QUERY_KEY,
  SETUP_QUERY_KEY,
  useConnections,
  useMcpCalls,
  useMcpTab,
  useProject,
  useProjectRepos,
  useSourceCards,
} from "@/api/queries";
import { CopySnippet } from "@/components/copy-snippet";
import { useIsNarrow } from "@/hooks/use-mobile";
import { LoadingState, QueryFallback } from "@/components/states";
import { ErrorText, Field } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { firstSyncLine } from "@/connections/state";
import { CHECK_DRAW_CLASS, stepMotion, useDirection } from "@/lib/motion";
import { cn, splitList } from "@/lib/utils";
import { CodeBlock, ConnectTab } from "@/mcp/connect-tab";
import { AllowAgent, AllowAgentDetails } from "@/mcp/allow-agent";
import { grantText, lastCallText, liveGrant } from "@/mcp/clients";
import { AppsEditor } from "@/projects/apps-editor";
import { projectConnections } from "@/projects/overview-state";
import { ReposEditor } from "@/projects/repos-editor";
import { BackContext } from "@/setup/back-context";
import { finishLaterStep, finishSetupLater, forgetFinishLater } from "@/setup/finish-later";
import { KeyStep } from "@/setup/key-step";
import { StarterQuestions } from "@/setup/starter-questions";
import { StepActions } from "@/setup/step-actions";
import {
  AGENT_SETUP_ASK,
  agentSteps,
  DEMO_SKIPPED_STEPS,
  demoWindowLabel,
  FOUNDER_QUESTION,
  HEALTH_QUESTION,
  type AgentStep,
  helperClientLine,
  helperCodexConfig,
  keyClosed,
  parseStep,
  previousStep,
  resumeStep,
  shownStep,
  STEP_GROUPS,
  STEP_HEADINGS,
  STEPS,
  stepHeaderText,
  stepLabel,
  type StepNumber,
  TOTP_HEADING,
} from "@/setup/steps";
import { SourceCatalog, TrademarkLine } from "@/sources/source-catalog";
import { connectedOf } from "@/sources/shared";

export const PASSWORD_MIN = 8;
const CALLS_POLL_MS = 5_000;

// --- the grouped vertical stepper --------------------------------------------------------------------------

function Stepper({
  step,
  furthest,
  demo,
  passedOver,
  hidden,
  keyOpen,
}: {
  step: StepNumber;
  furthest: StepNumber;
  demo: boolean;
  /** P24.95: the key backup is not confirmed yet (`downloaded_at`), so step 3 never shows a tick. */
  keyOpen: boolean;
  /** Steps the owner went past without doing them (no source, no repository): a dash, never a check. */
  passedOver: readonly StepNumber[];
  /** Human steps already done before this wizard opened (the admin setup page, P16.15): not listed. */
  hidden: readonly StepNumber[];
}) {
  const id = useId();
  return (
    <nav aria-label="Setup progress" className="space-y-4">
      {STEP_GROUPS.map((group, index) => (
        <div key={group.label} className="space-y-1">
          <p
            id={`${id}-${String(index)}`}
            className="text-xs font-semibold tracking-wide text-muted-foreground uppercase"
          >
            {group.label}
          </p>
          <ol aria-labelledby={`${id}-${String(index)}`} className="space-y-1">
            {group.steps
              .filter((number) => number === step || !hidden.includes(number))
              .map((number) => (
                <StepperItem
                  key={number}
                  number={number}
                  step={step}
                  furthest={furthest}
                  skipped={demo && DEMO_SKIPPED_STEPS.includes(number)}
                  passedOver={passedOver.includes(number)}
                  open={number === 3 && keyOpen}
                />
              ))}
          </ol>
        </div>
      ))}
    </nav>
  );
}

/** The one-row step indicator on a phone: "Step 4 of 6 · Your agent sets up" (P24.64, XF-05). */
function compactStepText(step: StepNumber): string {
  const { number, of, path } = stepLabel(step);
  const name = STEPS[step - 1] ?? "";
  return path === "agent"
    ? `Step ${String(number)} of ${String(of)} · ${name}`
    : `Set up by hand · ${String(number)} of ${String(of)} · ${name}`;
}

/**
 * P24.64 (XF-05): below 768 px the stepper folds into one tappable row, so the step heading and its first
 * command sit in the first screen; the row opens the full list. Wider, the list is always shown. A wide
 * screen gets a plain wrapper, not a details element, because a details without a summary draws the
 * browser's own "Details" row.
 */
function CompactStepper({ step, children }: { step: StepNumber; children: ReactNode }) {
  const narrow = useIsNarrow();
  if (!narrow) return <div data-stepper-full="">{children}</div>;
  return (
    // a new step starts folded again: the key remounts the row on each step
    <details key={step} data-stepper-compact="" className="group">
      <summary className="flex min-h-11 cursor-pointer list-none items-center gap-2 border-b border-border text-sm [&::-webkit-details-marker]:hidden">
        <span data-stepper-summary="" className="min-w-0 flex-1 font-medium">
          {compactStepText(step)}
        </span>
        <span className="shrink-0 text-xs text-muted-foreground">Show all steps</span>
        <ChevronDownIcon
          aria-hidden="true"
          className="size-4 shrink-0 text-muted-foreground transition-transform group-open:rotate-180"
        />
      </summary>
      <div className="pt-4">{children}</div>
    </details>
  );
}

function StepperItem({
  number,
  step,
  furthest,
  skipped,
  passedOver,
  open,
}: {
  number: StepNumber;
  step: StepNumber;
  furthest: StepNumber;
  skipped: boolean;
  passedOver: boolean;
  /** Its work is not done on the server yet (the key backup, P24.95): reachable, never ticked. */
  open: boolean;
}) {
  const name = STEPS[number - 1];
  // a tick only after the owner left the step (V-24): the shown step is a number in an accent ring
  const completed = !skipped && !passedOver && !open && number < furthest && number !== step;
  const dash = passedOver && number < furthest && number !== step;
  const place = stepLabel(number);
  const marker = (
    <span
      aria-hidden="true"
      data-step-marker=""
      data-path={place.path}
      data-position={place.path === "agent" ? String(place.number) : undefined}
      className={cn(
        "inline-flex size-6 shrink-0 items-center justify-center rounded-full border-2 text-xs",
        // P24.67 (ADR-0057): a done step is a success wash with its tick; brass is for actions only
        completed ? "border-success bg-success-soft text-success" : "border-border",
        number === step
          ? "border-foreground font-semibold text-foreground ring-2 ring-foreground/30"
          : null,
      )}
    >
      {completed ? (
        <CheckIcon className={cn("size-3", CHECK_DRAW_CLASS)} strokeWidth={3} />
      ) : dash ? (
        <MinusIcon className="size-3" strokeWidth={3} />
      ) : place.path === "agent" ? (
        place.number
      ) : (
        // the by-hand path is an alternative to step 4, not steps 5-7 after it
        <span className="size-1.5 rounded-full bg-current" />
      )}
    </span>
  );
  const instead =
    place.path === "hand" ? <span className="sr-only"> (instead of step 4)</span> : null;
  const row = "flex items-center gap-2 rounded-md px-2 py-1 text-sm";
  if (skipped) {
    // R-24: greyed with the reason, never struck through (a strikethrough reads as an error)
    return (
      <li className={cn(row, "text-muted-foreground")} data-demo-skipped="">
        {marker}
        <span className="flex min-w-0 flex-col">
          <span>
            {name}
            {instead}
          </span>
          <span className="text-xs">Not needed for the demo</span>
        </span>
      </li>
    );
  }
  if (number === step) {
    return (
      <li aria-current="step" className={cn(row, "bg-accent font-semibold text-foreground")}>
        {marker}
        {name}
        {completed ? <span className="sr-only"> (completed)</span> : null}
        {dash ? <span className="sr-only"> (skipped)</span> : null}
        {instead}
      </li>
    );
  }
  if (number <= furthest) {
    return (
      <li>
        <Link
          to="/setup"
          search={{ step: number }}
          className={cn(
            row,
            "text-foreground hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
          )}
        >
          {marker}
          {name}
          {completed ? <span className="sr-only"> (completed)</span> : null}
          {dash ? <span className="sr-only"> (skipped)</span> : null}
          {instead}
        </Link>
      </li>
    );
  }
  return (
    <li className={cn(row, "text-muted-foreground")}>
      {marker}
      {name}
      {instead}
    </li>
  );
}

/**
 * "Finish later" (P11.18): leaves the wizard for the Projects page and keeps the session; the page's
 * checklist leads with "Continue setup" back to this step. Signing out is the frame's Sign out only.
 */
function FinishLater({ step }: { step: StepNumber }) {
  const navigate = useNavigate();
  const hintId = useId();
  return (
    <div className="space-y-1 border-t border-border pt-4">
      <Button
        variant="outline"
        size="sm"
        aria-describedby={hintId}
        onClick={() => {
          finishSetupLater(step);
          void navigate({ to: "/projects" });
        }}
      >
        Finish later
      </Button>
      <p id={hintId} className="text-xs text-muted-foreground">
        Your progress is saved. Continue setup from the Projects page whenever you like.
      </p>
    </div>
  );
}

// --- 1. welcome ----------------------------------------------------------------------------------------

function WelcomeStep({ onNext }: { onNext: () => void }) {
  return (
    <>
      <ul className="list-disc space-y-2 pl-5">
        <li>
          MIA pulls your ad, revenue, store, analytics and code data into one store on your own
          server.
        </li>
        <li>
          Your AI agent reads it through one MCP server. MIA does not compute metrics: the analysis
          is your agent&apos;s.
        </li>
        <li>
          Ad changes your agent proposes are applied only after you approve each one in this panel.
        </li>
      </ul>
      <StepActions>
        <Button onClick={onNext}>Start setup</Button>
      </StepActions>
    </>
  );
}

// --- 2. admin password (+ optional TOTP) -----------------------------------------------------------------

function PasswordStep({
  auth,
  onNext,
  onSaved,
}: {
  auth: AuthStatus;
  onNext: () => void;
  /** The password is saved: the step turns into the two-factor offer, with its own heading (U-16). */
  onSaved: () => void;
}) {
  const client = useApi();
  const queryClient = useQueryClient();
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    if (code.trim() === "") {
      setError("Enter the setup code that mia setup-token printed.");
      return;
    }
    if (password.length < PASSWORD_MIN) {
      setError(`Use at least ${String(PASSWORD_MIN)} characters.`);
      return;
    }
    if (password !== confirm) {
      setError("The two passwords do not match.");
      return;
    }
    setBusy(true);
    const { data, error: failure } = await client.POST("/api/auth/setup", {
      body: { password, code: code.trim() },
    });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The password could not be saved."));
      return;
    }
    setCsrfToken(data.csrf_token);
    setSaved(true);
    onSaved();
    // The cached auth status still says "setup required, signed out": refresh it now, so Sign out shows
    // from here on (E-10), not only after the last step.
    void queryClient.invalidateQueries({ queryKey: AUTH_QUERY_KEY });
  }

  if (saved) return <TotpOffer password={password} onNext={onNext} />;
  if (!auth.setup_required) {
    return (
      <>
        <p role="status" className="flex items-center gap-2">
          <CircleCheckIcon className="size-4 text-success" aria-hidden="true" />
          Your admin password is set.
        </p>
        <p>
          {auth.totp_enabled
            ? "Two-factor sign-in is on."
            : "Two-factor sign-in is off. You can turn it on in Settings."}{" "}
          You can change the password in Settings.
        </p>
        <StepActions>
          <Button onClick={onNext}>Continue</Button>
        </StepActions>
      </>
    );
  }
  return (
    <form className="space-y-4" onSubmit={(event) => void submit(event)} noValidate>
      <p>This password protects the panel. MIA has a single admin.</p>
      <Field
        label="Setup code"
        hint="Run mia setup-token on the MIA server (docker exec mia mia setup-token) and enter the code it prints. It proves this install is yours."
      >
        {(id, hintId) => (
          <Input
            id={id}
            type="password"
            autoComplete="off"
            spellCheck={false}
            aria-describedby={hintId}
            value={code}
            onChange={(event) => {
              setCode(event.target.value);
            }}
          />
        )}
      </Field>
      <Field label="Password" hint={`At least ${String(PASSWORD_MIN)} characters.`}>
        {(id, hintId) => (
          <Input
            id={id}
            type="password"
            autoComplete="new-password"
            aria-describedby={hintId}
            value={password}
            onChange={(event) => {
              setPassword(event.target.value);
            }}
          />
        )}
      </Field>
      <Field label="Repeat the password">
        {(id) => (
          <Input
            id={id}
            type="password"
            autoComplete="new-password"
            value={confirm}
            onChange={(event) => {
              setConfirm(event.target.value);
            }}
          />
        )}
      </Field>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <StepActions>
        <Button type="submit" disabled={busy}>
          Save password
        </Button>
      </StepActions>
    </form>
  );
}

/** The two-factor offer right after the password is set; the admin setup page (P16.15) shows it too. */
export function TotpOffer({ password, onNext }: { password: string; onNext: () => void }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const [enrollment, setEnrollment] = useState<TotpEnrollmentInfo | null>(null);
  const [code, setCode] = useState("");
  const [enabled, setEnabled] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function begin() {
    setError(null);
    const { data, error: failure } = await client.POST("/api/auth/totp/setup", {
      body: { password },
    });
    if (data === undefined) setError(errorMessage(failure, "Two-factor sign-in could not start."));
    else setEnrollment(data);
  }

  async function confirm(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    const { response, error: failure } = await client.POST("/api/auth/totp/enable", {
      body: { code: code.trim() },
    });
    if (response.ok) {
      setEnabled(true);
      void queryClient.invalidateQueries({ queryKey: AUTH_QUERY_KEY });
    } else setError(errorMessage(failure, "That code was not accepted."));
  }

  const skip = (
    <Button type="button" variant="ghost" onClick={onNext}>
      Skip for now
    </Button>
  );
  return (
    <div className="space-y-4">
      <p role="status">The password is saved and you are signed in.</p>
      <h2 className="text-lg font-semibold">Two-factor sign-in (recommended)</h2>
      {enabled ? (
        <>
          <p role="status" className="flex items-center gap-2">
            <CircleCheckIcon className="size-4 text-success" aria-hidden="true" />
            Two-factor sign-in is on. Sign-ins now also ask for a code.
          </p>
          {error === null ? null : <ErrorText>{error}</ErrorText>}
          <StepActions>
            <Button onClick={onNext}>Continue</Button>
          </StepActions>
        </>
      ) : enrollment === null ? (
        <>
          <p>Require a code from your authenticator app each time you sign in.</p>
          {error === null ? null : <ErrorText>{error}</ErrorText>}
          <StepActions>
            <Button onClick={() => void begin()}>Set up two-factor sign-in</Button>
            {skip}
          </StepActions>
        </>
      ) : (
        <form className="space-y-3" onSubmit={(event) => void confirm(event)}>
          <p>
            Add this secret to your authenticator app. Copy it now; you cannot view it again.{" "}
            <code className="rounded bg-muted px-1 break-all">{enrollment.secret}</code>
          </p>
          <p className="text-sm break-all text-muted-foreground">{enrollment.otpauth_uri}</p>
          <Field label="Code from the app">
            {(id) => (
              <Input
                id={id}
                inputMode="numeric"
                autoComplete="one-time-code"
                value={code}
                onChange={(event) => {
                  setCode(event.target.value);
                }}
              />
            )}
          </Field>
          {error === null ? null : <ErrorText>{error}</ErrorText>}
          <StepActions>
            <Button type="submit">Turn on two-factor sign-in</Button>
            {skip}
          </StepActions>
        </form>
      )}
    </div>
  );
}

// --- 4. let your agent set up MIA ------------------------------------------------------------------------

/** The demo card's promise (V-13); MIA has no "remove demo data" yet, so the card does not offer it. */
const DEMO_CARD_TEXT =
  "Three sample app projects with ads, revenue and store data. Ask your agent questions in a couple of minutes.";

/** How often step 4 reads the setup state while the agent works (P24.11). */
const AGENT_POLL_MS = 5_000;

/** Where step 4 goes next: the demo or the agent's own path to the agent step, by hand to the first project. */
type ModeNext = "demo" | "connect" | "agent";

/**
 * P24.11 (X-31): the steps MCP already does, as one progress list from the setup state `setup_status`
 * returns, each open line with what to ask the agent in plain words.
 */
function AgentProgressList({ setup }: { setup: SetupState }) {
  const projectId = setup.project_id ?? "";
  const own = projectId !== "" && setup.mode !== "demo";
  // the project's reads follow the polled setup state, so what the agent adds shows up too
  const poll = { refetchInterval: setup.completed ? false : AGENT_POLL_MS } as const;
  const project = useProject(projectId, own, poll);
  const repos = useProjectRepos(projectId, own, poll);
  const connections = useConnections(poll);
  const detail = project.data;
  const steps = agentSteps(setup, detail?.project.name ?? null, [
    detail?.project.apps.length ?? null,
    detail === undefined || connections.data === undefined
      ? null
      : projectSourceCount(detail, connections.data),
    repos.data?.length ?? null,
  ]);
  return (
    <section aria-labelledby="agent-progress" className="space-y-2">
      <h2 id="agent-progress" className="text-lg font-semibold">
        What your agent does
      </h2>
      <ul aria-labelledby="agent-progress" className="space-y-1 break-words">
        {steps.map((item) => (
          <AgentStepRow key={item.id} item={item} />
        ))}
      </ul>
    </section>
  );
}

/** What an agent step's state reads as; an open step also says what to ask the agent. */
const AGENT_STATE_TEXT: Record<AgentStep["state"], string> = {
  done: "Done",
  waiting: "Waiting for your agent",
  running: "Loading…",
  failed: "Failed; ask your agent to try again",
  not_needed: "Not needed for the demo",
};

function AgentStepRow({ item }: { item: AgentStep }) {
  const open = item.state === "waiting" || item.state === "failed";
  return (
    <li
      className="flex items-start gap-2"
      aria-live="polite"
      data-agent-step={item.id}
      data-state={item.state}
    >
      {/* P24.36 (OPS-15): the icon stays beside the text at any width; the text wraps, never the icon */}
      {item.state === "done" ? (
        <CircleCheckIcon className="mt-1 size-4 shrink-0 text-success" aria-hidden="true" />
      ) : item.state === "running" ? (
        <Loader2Icon
          className="mt-1 size-4 shrink-0 animate-spin text-muted-foreground"
          aria-hidden="true"
        />
      ) : item.state === "not_needed" ? (
        <MinusIcon className="mt-1 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
      ) : (
        <CircleIcon className="mt-1 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
      )}
      <span className="min-w-0 flex-1">
        {item.label}
        {item.detail == null ? null : `: ${item.detail}`}
        {` · ${AGENT_STATE_TEXT[item.state]}`}
        {open ? ` · Ask your agent to ${item.ask}.` : null}
      </span>
    </li>
  );
}

/** The sentence to give the agent, in the shared copy box (P24.11, P24.63). */
function AskLine() {
  return <CopySnippet kind="command" label="What to ask your agent" text={AGENT_SETUP_ASK} />;
}

/** P24.11: until a local agent grant exists, the human may allow this machine's agent (collapsed). */
function AllowAgentLater() {
  const tab = useMcpTab();
  if (tab.data === undefined || liveGrant(tab.data) !== undefined) return null;
  return <AllowAgentDetails />;
}

/**
 * P24.11: connect the agent first. Claude Code and Codex on this machine need no token (the `agent-header`
 * helper, P21.03); other clients get one on Agents & access. Copy-only lines.
 */
function ConnectAgentFirst() {
  const tab = useMcpTab();
  if (tab.data === undefined) return <QueryFallback query={tab} label="the agent settings" />;
  return (
    <section aria-labelledby="agent-connect" className="space-y-3">
      <h2 id="agent-connect" className="text-lg font-semibold">
        1. Connect your agent
      </h2>
      <p className="text-sm">
        Claude Code on this machine needs no token. Other clients get one on Agents &amp; access.
      </p>
      <CodeBlock
        code={{ label: "Claude Code command", text: helperClientLine(tab.data.endpoint) }}
      />
      <CodeBlock
        code={{
          label: "Codex config",
          kind: "config",
          text: helperCodexConfig(tab.data.endpoint),
        }}
      />
    </section>
  );
}

function ModeStep({ setup, onNext }: { setup: SetupState; onNext: (next: ModeNext) => void }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const hintId = useId();
  // Poll while the demo data loads in the background, and slowly while the agent works (P24.11).
  const { data: current } = useQuery({
    queryKey: SETUP_QUERY_KEY,
    queryFn: async () => {
      const { data, error: failure } = await client.GET("/api/setup");
      if (data === undefined) throw new Error(errorMessage(failure, "setup state unavailable"));
      return data;
    },
    refetchInterval: (query) => {
      const state = query.state.data;
      if (state === undefined || state.completed) return false;
      return state.mode === "demo" && state.demo.status === "running" ? 1000 : AGENT_POLL_MS;
    },
    initialData: setup,
  });
  const demo = current.mode === "demo" ? current.demo : null;

  async function choose(mode: "demo" | "connect") {
    setError(null);
    const { data, error: failure } = await client.POST("/api/setup/mode", { body: { mode } });
    if (data === undefined) {
      setError(errorMessage(failure, "The choice could not be saved."));
      return;
    }
    queryClient.setQueryData(SETUP_QUERY_KEY, data);
    if (mode === "connect") onNext("connect");
  }

  if (demo !== null && demo.status === "running") {
    return (
      <>
        <p role="status" aria-live="polite" className="flex items-center gap-2">
          <Loader2Icon className="size-4 shrink-0 animate-spin" aria-hidden="true" />
          Loading demo data… about a minute.
        </p>
        {/* R-24: Back waits until the load is done */}
        <StepActions backDisabled />
      </>
    );
  }
  if (demo !== null && demo.status === "done") {
    return (
      <>
        <p role="status">
          The demo data is loaded: three sample app projects with their apps, sources and twelve
          months of data.
        </p>
        {demoWindowLabel(demo) === null ? null : (
          <p className="text-sm text-muted-foreground" data-demo-window="">
            {demoWindowLabel(demo)}
          </p>
        )}
        <StarterQuestions questions={current.starter_questions} />
        <StepActions>
          <Button
            onClick={() => {
              onNext("demo");
            }}
          >
            Continue
          </Button>
        </StepActions>
      </>
    );
  }
  if (current.completed) {
    return (
      <>
        <p>The setup is finished, so this choice can no longer change.</p>
        <StepActions>
          <Button
            onClick={() => {
              onNext(current.mode === "demo" ? "demo" : "connect");
            }}
          >
            Continue
          </Button>
        </StepActions>
      </>
    );
  }
  // the agent chose your apps and made the first project: the rest is its work, the human goes on
  const agentReady = current.mode === "connect" && current.project_id !== null;
  return (
    <>
      <p>Your agent can set MIA up for you: connect it, ask it, and watch its progress here.</p>
      <ConnectAgentFirst />
      <section aria-labelledby="agent-ask" className="space-y-2">
        <h2 id="agent-ask" className="text-lg font-semibold">
          2. Ask your agent
        </h2>
        <AskLine />
      </section>
      <AgentProgressList setup={current} />
      <AllowAgentLater />
      {demo !== null && demo.status === "failed" ? (
        <ErrorText>The demo data could not be loaded: {demo.error ?? "unknown error"}</ErrorText>
      ) : null}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <div className="space-y-2 rounded-lg border border-border p-4">
        <h2 className="font-semibold">Explore the demo</h2>
        <p className="text-sm text-muted-foreground">{DEMO_CARD_TEXT}</p>
        <Button variant="outline" onClick={() => void choose("demo")}>
          {demo !== null && demo.status === "failed"
            ? "Try the demo data again"
            : "Try with demo data"}
        </Button>
      </div>
      <details className="rounded-lg border border-border p-4">
        <summary className="cursor-pointer font-semibold">Set up by hand</summary>
        <div className="mt-2 space-y-2">
          <p className="text-sm text-muted-foreground">
            Create your first project, add its apps, sources and repository yourself.
          </p>
          <Button
            variant={current.mode === "connect" ? "default" : "outline"}
            onClick={() => void choose("connect")}
          >
            Set up my apps
          </Button>
        </div>
      </details>
      <StepActions>
        <Button
          disabled={!agentReady}
          aria-describedby={agentReady ? undefined : hintId}
          onClick={() => {
            onNext("agent");
          }}
        >
          Continue
        </Button>
        {agentReady ? null : (
          <p id={hintId} className="text-sm text-muted-foreground">
            Continue opens once your agent has created the first project.
          </p>
        )}
      </StepActions>
    </>
  );
}

// --- 5. first project ------------------------------------------------------------------------------------------

function ProjectStep({ setup, onNext }: { setup: SetupState; onNext: () => void }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [aliases, setAliases] = useState("");
  const [error, setError] = useState<string | null>(null);

  if (setup.project_id !== null) {
    return <FirstProjectApps projectId={setup.project_id} onNext={onNext} />;
  }
  if (setup.completed) {
    return (
      <>
        <p>No project was created in the setup. Add your projects on the Projects page.</p>
        <StepActions>
          <Button onClick={onNext}>Continue</Button>
        </StepActions>
      </>
    );
  }

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    if (name.trim() === "") {
      setError("Enter the project's name.");
      return;
    }
    const { data, error: failure } = await client.POST("/api/setup/project", {
      body: { name: name.trim(), aliases: splitList(aliases) },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The project could not be created."));
      return;
    }
    queryClient.setQueryData(SETUP_QUERY_KEY, data);
  }

  return (
    <form className="space-y-4" onSubmit={(event) => void submit(event)} noValidate>
      <p>A project is one of your products: its apps, sources, campaigns and code.</p>
      <Field label="Project name">
        {(id) => (
          <Input
            id={id}
            value={name}
            onChange={(event) => {
              setName(event.target.value);
            }}
          />
        )}
      </Field>
      <Field
        label="Other project names (optional)"
        hint="Other names you might use when asking your agent, separated by commas (for example: notes, snap)."
      >
        {(id, hintId) => (
          <Input
            id={id}
            aria-describedby={hintId}
            value={aliases}
            onChange={(event) => {
              setAliases(event.target.value);
            }}
          />
        )}
      </Field>
      <p className="text-sm text-muted-foreground">
        Next you add the project&apos;s iOS and Android apps.
      </p>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <StepActions>
        <Button type="submit">Create project</Button>
      </StepActions>
    </form>
  );
}

/** Step 5, second half: the project's apps, with the same editor as the project's Apps tab. */
function FirstProjectApps({ projectId, onNext }: { projectId: string; onNext: () => void }) {
  const project = useProject(projectId);
  return (
    <div className="space-y-4">
      {project.data === undefined ? null : (
        <p role="status" className="flex items-center gap-2">
          <CircleCheckIcon className="size-4 text-success" aria-hidden="true" />
          {project.data.project.name} created.
        </p>
      )}
      <h2 className="text-lg font-semibold">Add your apps</h2>
      <p>
        Add the iOS and Android apps for this project. You can add more later on the project&apos;s
        Apps tab.
      </p>
      <QueryFallback query={project} label="the project" />
      {project.data === undefined ? null : <AppsEditor detail={project.data} />}
      <StepActions>
        <Button onClick={onNext}>Continue</Button>
      </StepActions>
    </div>
  );
}

// --- 6. sources ----------------------------------------------------------------------------------------------

function SourcesStep({ projectId, onNext }: { projectId: string | null; onNext: () => void }) {
  const cards = useSourceCards(projectId);
  const hintId = useId();
  const connected = (cards.data ?? []).filter((c) => connectedOf(c).length > 0).length;
  return (
    <>
      {projectId === null ? (
        <ErrorText>Create the first project before its sources.</ErrorText>
      ) : (
        <SourceCatalog projectId={projectId} inWizard />
      )}
      <StepActions>
        {connected > 0 ? (
          <Button onClick={onNext}>Continue</Button>
        ) : (
          <>
            <Button variant="outline" aria-describedby={hintId} onClick={onNext}>
              Skip for now
            </Button>
            <p id={hintId} className="text-sm text-muted-foreground">
              You can connect sources later from the project.
            </p>
          </>
        )}
        {projectId === null ? null : <TrademarkLine className="ml-auto" />}
      </StepActions>
    </>
  );
}

// --- 7. GitHub -----------------------------------------------------------------------------------------------

/** Step 7: the same editor as the project's Repos tab (P8.01); optional, so it can be skipped. */
function GithubStep({ projectId, onNext }: { projectId: string | null; onNext: () => void }) {
  const repos = useProjectRepos(projectId ?? "", projectId !== null);
  const added = (repos.data?.length ?? 0) > 0;
  return (
    <>
      <p>
        Connect GitHub so your agent can read your app&apos;s code alongside its data. Optional; you
        can do this later on the project&apos;s Repositories tab.
      </p>
      {projectId === null ? (
        <ErrorText>Create the first project before its repositories.</ErrorText>
      ) : (
        <ReposEditor projectId={projectId} />
      )}
      <StepActions>
        <Button variant={added ? "default" : "outline"} onClick={onNext}>
          {added ? "Continue" : "Skip for now"}
        </Button>
      </StepActions>
    </>
  );
}

// --- 8. agent access ------------------------------------------------------------------------------------------

/**
 * Step 8 (P24.59, INDIE-07): what keeps the agent connected after setup. Helper tokens are setup principals
 * that die at completion (`mia.mcp.tokens`), so only the local agent grant, an active kind "token" token or
 * an OAuth sign-in lets the owner finish.
 */
function AgentStep({ setup, onNext }: { setup: SetupState; onNext: () => void }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const tab = useMcpTab();
  const [token, setToken] = useState<McpIssuedToken | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const hintId = useId();
  const machineId = useId();
  const othersId = useId();
  // ChatGPT signs in with OAuth (its tokens live outside the panel's token list): it needs no token
  const [signsIn, setSignsIn] = useState(false);
  const grant = tab.data === undefined ? undefined : liveGrant(tab.data);
  const hasToken =
    token !== null || (tab.data?.tokens.some((t) => t.kind === "token" && t.active) ?? false);
  const ready = grant !== undefined || hasToken || signsIn;

  async function finish() {
    setError(null);
    if (setup.completed) {
      onNext();
      return;
    }
    setBusy(true);
    const { data, error: failure } = await client.POST("/api/setup/complete");
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The setup could not be finished."));
      return;
    }
    // The cached auth status may still say "setup required" from the first page load and the cached
    // setup state says "not completed": refresh both, or "Open the panel" would send the owner back.
    queryClient.setQueryData(SETUP_QUERY_KEY, data);
    await queryClient.invalidateQueries({ queryKey: AUTH_QUERY_KEY });
    onNext();
  }

  return (
    <>
      <p>
        After setup your agent reaches MIA only with your permission. The Agents page manages this
        later (more agents, revoking access, recent calls).
      </p>
      <QueryFallback query={tab} label="the agent settings" />
      {tab.data === undefined ? null : (
        <>
          <section aria-labelledby={machineId} className="space-y-3">
            <h2 id={machineId} className="text-lg font-semibold">
              This machine (Claude Code, Codex)
            </h2>
            {grant === undefined ? (
              <>
                <p className="text-sm">
                  After setup, agent-header makes a token only if you allow it here.
                </p>
                <AllowAgent onNext={() => undefined} />
              </>
            ) : (
              <p className="text-sm">{grantText(grant)}</p>
            )}
          </section>
          <section aria-labelledby={othersId} className="space-y-3">
            <h2 id={othersId} className="text-lg font-semibold">
              Other clients (optional)
            </h2>
            <ConnectTab
              tab={tab.data}
              issued={token}
              tryAsking={false}
              onSignsIn={setSignsIn}
              onIssued={(issued) => {
                setToken(issued);
                if (issued !== null)
                  void queryClient.invalidateQueries({ queryKey: MCP_QUERY_KEY });
              }}
            />
          </section>
        </>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <StepActions>
        <Button
          disabled={!ready || busy}
          aria-describedby={ready ? undefined : hintId}
          onClick={() => void finish()}
        >
          Finish setup
        </Button>
        {ready ? null : (
          <p id={hintId} className="text-sm text-muted-foreground">
            Allow the agent on this machine or create a token: after setup your agent can&apos;t
            reach MIA without one.
          </p>
        )}
      </StepActions>
    </>
  );
}

// --- 9. done ---------------------------------------------------------------------------------------------

function ChecklistItem({
  done,
  children,
  action,
  live = false,
}: {
  done: boolean;
  children: ReactNode;
  action?: ReactNode;
  /** A row that changes on its own (the agent's first call): announced politely. */
  live?: boolean;
}) {
  return (
    <li className="flex flex-wrap items-center gap-2" aria-live={live ? "polite" : undefined}>
      {done ? (
        <CircleCheckIcon className="size-4 text-success" aria-hidden="true" />
      ) : (
        <CircleIcon className="size-4 text-muted-foreground" aria-hidden="true" />
      )}
      <span>{children}</span>
      <span className="sr-only">{done ? "(done)" : "(to do)"}</span>
      {action}
    </li>
  );
}

/** The project's own connections and the shared ones bound to it; an unbound shared account does not count. */
/**
 * The project's sources: its own connections and the ones bound to it. With the connection summaries, a
 * connection whose key is not saved yet (an agent made it and opened the key page) is no source: the human
 * still has that step to do (KARAR review r1).
 */
function projectSourceCount(
  detail: ProjectDetail | undefined,
  connections?: readonly ConnectionSummary[],
): number {
  if (detail === undefined) return 0;
  const keyed =
    connections === undefined
      ? null
      : new Set(connections.filter((c) => c.credential_set || c.demo).map((c) => c.connection_id));
  return new Set(
    [
      ...detail.connections.filter((c) => c.level === "project").map((c) => c.connection_id),
      ...detail.bindings.map((b) => b.connection_id),
    ].filter((id) => keyed === null || keyed.has(id)),
  ).size;
}

// P24.64 (XF-16): a link action reads as a link: underlined, thicker on hover
const LINK_CLASS = "text-primary underline underline-offset-4 hover:decoration-2";

/**
 * The Done step's sources row (P13.25, R-01): one source by name with its first-sync line in the one
 * status model's words ("RevenueCat connected · First sync at 2:00 PM (in about 20 min)"), more as a count.
 */
function sourcesText(count: number, connections: readonly ConnectionSummary[]): string {
  const [only] = connections;
  if (count !== 1 || only === undefined) {
    return count === 1 ? "1 source connected" : `${String(count)} sources connected`;
  }
  const line = only.sync.has_data ? "data available" : firstSyncLine(only);
  return line === null
    ? `${only.display_name} connected`
    : `${only.display_name} connected · ${line}`;
}

/**
 * The agent row of the Done checklist (P13.21, V-06): a token is not a connection. It reads "Token
 * created · waiting for your agent's first call" until the call log has a call.
 */
function AgentChecklistItem({ tokens, allowed }: { tokens: number; allowed: boolean }) {
  // An OAuth agent (ChatGPT) has no panel token but its calls arrive all the same (P13 review r1)
  // P12.09: the header helper's setup calls are no connection until the human allowed the local agent
  const calls = useMcpCalls("", CALLS_POLL_MS, !allowed);
  const last = calls.data?.calls[0] ?? null;
  if (tokens === 0 && last === null) {
    return (
      <ChecklistItem
        done={false}
        action={
          <Link className={LINK_CLASS} to="/agents">
            Create token
          </Link>
        }
      >
        Agent: no token yet
      </ChecklistItem>
    );
  }
  if (last === null) {
    return (
      <ChecklistItem done={false} live>
        Token created · waiting for your agent&apos;s first call
      </ChecklistItem>
    );
  }
  return (
    <ChecklistItem done live>
      Agent connected · {lastCallText(last.called_at).replace(/^Last call/, "last call")}
    </ChecklistItem>
  );
}

function DoneStep({ setup }: { setup: SetupState }) {
  const projectId = setup.project_id;
  const project = useProject(projectId ?? "", projectId !== null);
  const repos = useProjectRepos(projectId ?? "", projectId !== null);
  const tab = useMcpTab();
  const connections = useConnections();
  const detail = projectId === null ? undefined : project.data;
  const appCount = detail?.project.apps.length ?? 0;
  const sourceCount = projectSourceCount(detail, connections.data);
  const repoCount = repos.data?.length ?? 0;
  const tokens = tab.data?.tokens.filter((t) => t.active && t.kind !== "helper").length ?? 0;
  const key = setup.master_key;
  const keySaved = !key.generated || key.downloaded_at !== null;
  const demo = setup.mode === "demo" && setup.demo.status === "done";
  const sourcesReady = sourceCount > 0 || demo;
  // R-23: the founder's question once there is data to answer it, the health check before
  const hasData = demo || (connections.data ?? []).some((c) => c.demo || c.sync.has_data);

  return (
    <>
      <p>You&apos;re set up.</p>
      {demo && demoWindowLabel(setup.demo) !== null ? (
        <p className="text-sm text-muted-foreground" data-demo-window="">
          {demoWindowLabel(setup.demo)}
        </p>
      ) : null}
      {/* one checklist (V-06): what the setup did and what is still open, never twice */}
      <section aria-labelledby="setup-checklist" className="space-y-2">
        <h2 id="setup-checklist" className="text-lg font-semibold">
          Setup checklist
        </h2>
        <ul className="space-y-1">
          <ChecklistItem done>Admin account</ChecklistItem>
          <ChecklistItem done={keySaved}>
            {!key.generated
              ? "Encryption key: you supplied the key file"
              : key.downloaded_at !== null
                ? "Encryption key saved"
                : "Encryption key: no backup confirmed; the key file stays only on this server"}
          </ChecklistItem>
          {demo ? <ChecklistItem done>Demo data: three sample projects</ChecklistItem> : null}

          {projectId === null || detail === undefined ? null : (
            <>
              <ChecklistItem
                done={appCount > 0}
                action={
                  appCount > 0 ? null : (
                    <Link
                      className={LINK_CLASS}
                      to="/projects/$projectId/apps"
                      params={{ projectId }}
                    >
                      Add app
                    </Link>
                  )
                }
              >
                {detail.project.name} ({appCount === 1 ? "1 app" : `${String(appCount)} apps`})
              </ChecklistItem>
              <ChecklistItem
                done={sourceCount > 0}
                action={
                  sourceCount > 0 ? null : (
                    <Link
                      className={LINK_CLASS}
                      to="/projects/$projectId/sources"
                      params={{ projectId }}
                    >
                      Connect a source
                    </Link>
                  )
                }
              >
                {sourceCount === 0
                  ? "Sources: none connected yet"
                  : sourcesText(sourceCount, projectConnections(projectId, connections.data ?? []))}
              </ChecklistItem>
            </>
          )}
          {tab.data === undefined ? null : (
            <AgentChecklistItem
              tokens={tokens}
              allowed={tab.data.tokens.some((t) => t.active && t.kind === "grant")}
            />
          )}
          {projectId === null ? null : (
            <ChecklistItem
              done={repoCount > 0}
              action={
                repoCount > 0 ? null : (
                  <Link
                    className={LINK_CLASS}
                    to="/projects/$projectId/repos"
                    params={{ projectId }}
                  >
                    Add repository
                  </Link>
                )
              }
            >
              GitHub (optional)
            </ChecklistItem>
          )}
        </ul>
      </section>
      {/* one label for the question (P13.32): the block's own "Ask your agent" */}
      {sourcesReady ? null : <p>Connect a source so your agent has data to read first.</p>}
      {demo ? (
        // P22.08: the demo's own questions, from the same list as `mia demo` and setup_status
        <StarterQuestions questions={setup.starter_questions} />
      ) : (
        <CodeBlock
          code={{
            label: "Ask your agent",
            text: hasData ? FOUNDER_QUESTION : HEALTH_QUESTION,
          }}
        />
      )}
      <StepActions>
        <Button asChild>
          <Link to="/projects">Go to projects</Link>
        </Button>
        <Button asChild variant="outline">
          <Link to="/agents">Open Agents</Link>
        </Button>
      </StepActions>
    </>
  );
}

/** The optional steps the owner went past without doing them: Sources with none connected, GitHub with no repository. */
function usePassedOverSteps(
  setup: SetupState | null,
  furthest: StepNumber,
  demo: boolean,
): StepNumber[] {
  const projectId = setup?.project_id ?? null;
  const ask = projectId !== null && !demo;
  const project = useProject(projectId ?? "", ask && furthest > 6);
  const repos = useProjectRepos(projectId ?? "", ask && furthest > 7);
  if (!ask) return [];
  const passed: StepNumber[] = [];
  if (furthest > 6 && project.data !== undefined && projectSourceCount(project.data) === 0)
    passed.push(6);
  if (furthest > 7 && repos.data !== undefined && repos.data.length === 0) passed.push(7);
  return passed;
}

// --- the wizard --------------------------------------------------------------------------------------------

/**
 * The first-launch wizard (P13.06). The step lives in the URL (`/setup?step=N`), so a reload or browser Back
 * stays in the wizard; the server's progress caps how far it may go.
 */
export function SetupWizard({
  auth,
  setup,
  setupError,
}: {
  auth: AuthStatus;
  setup: SetupState | null;
  setupError: string | null;
}) {
  const navigate = useNavigate();
  const search: { step?: unknown } = useSearch({ strict: false });
  const requested = parseStep(search.step);
  // back from "Finish later" (P11.18): the step the owner left counts as reached, so the link returns there
  const [reached, setReached] = useState<StepNumber>(() => finishLaterStep() ?? 1);
  // the two-factor offer after the password is saved has its own heading (U-16)
  const [totpOffer, setTotpOffer] = useState(false);
  // the password was saved here: the cached auth status may still say "setup required" until its refresh
  // answers, and must not hold the wizard on step 2 (or write ?step=2 back into the URL) meanwhile
  const [passwordSaved, setPasswordSaved] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const first = useRef(true);
  // P24.11: human steps done before this wizard opened (the P16.15 admin setup page, or an earlier visit)
  // leave the stepper; the password counts only if it was set before, the key only together with it
  const [passwordAtOpen] = useState(() => !auth.setup_required);
  const [keyAtOpen, setKeyAtOpen] = useState<boolean | null>(() =>
    setup === null ? null : keyClosed(setup),
  );
  if (keyAtOpen === null && setup !== null) setKeyAtOpen(keyClosed(setup));

  const signedIn = auth.authenticated && !auth.setup_required;
  const waiting = (signedIn || passwordSaved) && setup === null && requested !== 2;
  const demo = setup?.mode === "demo";
  let furthest: StepNumber;
  if (auth.setup_required && !passwordSaved)
    furthest = 2; // the welcome step is information only
  else if (setup === null) furthest = Math.max(reached, 2) as StepNumber;
  else furthest = Math.max(reached, resumeStep(auth, setup)) as StepNumber;
  // a fresh install opens on Welcome; otherwise the wizard resumes at the furthest step
  const fallback: StepNumber = auth.setup_required && reached < 2 ? 1 : furthest;
  const step = shownStep(requested ?? fallback, furthest, demo);
  const direction = useDirection(step);
  const passedOver = usePassedOverSteps(setup, furthest, demo);
  const hidden: StepNumber[] = [];
  if (passwordAtOpen && !passwordSaved) {
    hidden.push(2);
    if (keyAtOpen === true) hidden.push(3);
  }

  useEffect(() => {
    // Back in the wizard: the home page sends an unfinished setup here again until the next "Finish later".
    forgetFinishLater();
  }, []);

  useEffect(() => {
    // Move focus to the new step's heading so keyboard and screen reader users follow the wizard.
    if (first.current) {
      first.current = false;
      return;
    }
    heading.current?.focus();
  }, [step]);

  useEffect(() => {
    // Write the shown step into the URL once it is known, so browser Back returns to it later.
    if (!waiting && requested !== step) {
      void navigate({ to: "/setup", search: { step }, replace: true });
    }
  }, [navigate, requested, step, waiting]);

  function goTo(next: StepNumber) {
    setTotpOffer(false);
    setReached((current) => (next > current ? next : current));
    void navigate({ to: "/setup", search: { step: next } });
  }

  if (waiting) {
    return setupError === null ? (
      <LoadingState label="the setup" shape="detail" />
    ) : (
      <ErrorText>{setupError}</ErrorText>
    );
  }

  let body: ReactNode;
  if (step === 1) {
    body = (
      <WelcomeStep
        onNext={() => {
          goTo(2);
        }}
      />
    );
  } else if (step === 2) {
    body = (
      <PasswordStep
        auth={auth}
        onNext={() => {
          goTo(3);
        }}
        onSaved={() => {
          setPasswordSaved(true);
          setTotpOffer(true);
        }}
      />
    );
  } else if (setup === null) {
    body = <ErrorText>{setupError ?? "The setup state could not be loaded."}</ErrorText>;
  } else if (step === 3) {
    body = (
      <KeyStep
        setup={setup}
        totpEnabled={auth.totp_enabled}
        onNext={() => {
          goTo(4);
        }}
      />
    );
  } else if (step === 4) {
    body = (
      <ModeStep
        setup={setup}
        onNext={(next) => {
          goTo(next === "connect" ? 5 : 8);
        }}
      />
    );
  } else if (step === 5) {
    body = (
      <ProjectStep
        setup={setup}
        onNext={() => {
          goTo(6);
        }}
      />
    );
  } else if (step === 6) {
    body = (
      <SourcesStep
        projectId={setup.project_id}
        onNext={() => {
          goTo(7);
        }}
      />
    );
  } else if (step === 7) {
    body = (
      <GithubStep
        projectId={setup.project_id}
        onNext={() => {
          goTo(8);
        }}
      />
    );
  } else if (step === 8) {
    body = (
      <AgentStep
        setup={setup}
        onNext={() => {
          goTo(9);
        }}
      />
    );
  } else {
    body = <DoneStep setup={setup} />;
  }

  const previous = previousStep(step, demo);
  const headingText =
    step === 2 && totpOffer ? TOTP_HEADING : (STEP_HEADINGS[step] ?? STEPS[step - 1]);
  return (
    <div className="grid gap-8 md:grid-cols-[15rem_1fr]">
      <aside className="space-y-4">
        <CompactStepper step={step}>
          <Stepper
            step={step}
            furthest={furthest}
            demo={demo}
            passedOver={passedOver}
            hidden={hidden}
            keyOpen={setup !== null && !keyClosed(setup)}
          />
        </CompactStepper>
        {signedIn && setup !== null && !setup.completed ? <FinishLater step={step} /> : null}
      </aside>
      <section className="min-w-0 space-y-6" aria-labelledby="setup-step-heading">
        <header className="space-y-2">
          <p className="text-sm text-muted-foreground">{stepHeaderText(step)}</p>
          <h1
            id="setup-step-heading"
            ref={heading}
            tabIndex={-1}
            className="text-2xl font-semibold focus:outline-none"
          >
            {headingText}
          </h1>
        </header>
        {/* P13.13: the step content cross-fades with an 8 px slide in the direction of travel. */}
        <div
          key={step}
          data-motion="step"
          data-direction={direction}
          className={cn("space-y-4", stepMotion(direction))}
        >
          <BackContext
            value={
              previous === null
                ? null
                : () => {
                    goTo(previous);
                  }
            }
          >
            {body}
          </BackContext>
        </div>
      </section>
    </div>
  );
}
