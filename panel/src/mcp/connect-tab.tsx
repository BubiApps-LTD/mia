// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import { CircleCheck, Download, Hourglass, TriangleAlert } from "lucide-react";
import { useEffect, useId, useState } from "react";

import type { McpIssuedToken, McpTab } from "@/api/client";
import { useMcpCalls } from "@/api/queries";
import { QueryFallback } from "@/components/states";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { formatUtc } from "@/connections/shared";
import {
  type AgentPlace,
  CLIENTS,
  type ClientId,
  clientsFor,
  clientSteps,
  defaultTokenName,
  hasPlaceholder,
  lastCallText,
  PLACES,
  type StepCode,
  TRY_ASKING,
  usesToken,
} from "@/mcp/clients";
import { TokenCreateForm } from "@/mcp/token-flow";

const CALLS_POLL_MS = 5_000;
const CLOCK_MS = 30_000;

/** Classes of every terminal block: foreground on muted, a pair the rendered-contrast e2e holds to AA. */
export const TERMINAL_CLASS =
  "overflow-x-auto rounded-md bg-muted p-3 font-mono text-xs break-all whitespace-pre-wrap text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";

/**
 * A terminal block with a Copy button; the button copies exactly the shown text. A block that still holds
 * the token placeholder cannot be copied (V-07): the button is disabled and says why.
 */
export function CodeBlock({ code }: { code: StepCode }) {
  const [copied, setCopied] = useState(false);
  const hintId = useId();
  const blocked = hasPlaceholder(code.text);
  return (
    <div className="space-y-1">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-sm font-medium">{code.label}</span>
        <span className="flex items-center gap-2">
          {blocked ? (
            <span id={hintId} className="text-xs text-muted-foreground">
              Create a token above first.
            </span>
          ) : null}
          <Button
            size="sm"
            variant="outline"
            aria-label={`Copy ${code.label}`}
            aria-describedby={blocked ? hintId : undefined}
            disabled={blocked}
            onClick={() => {
              void navigator.clipboard.writeText(code.text).then(() => {
                setCopied(true);
              });
            }}
          >
            {copied ? "Copied" : "Copy"}
          </Button>
        </span>
      </div>
      <pre tabIndex={0} role="region" aria-label={code.label} className={TERMINAL_CLASS}>
        {code.text}
      </pre>
      <span role="status" className="sr-only">
        {copied ? `${code.label} copied` : ""}
      </span>
    </div>
  );
}

function useNow(intervalMs: number): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = setInterval(() => {
      setNow(new Date());
    }, intervalMs);
    return () => {
      clearInterval(timer);
    };
  }, [intervalMs]);
  return now;
}

/** "Waiting for first call…" → "Last call N min ago", from the existing call log (`GET /api/mcp/calls`). */
function CallStatus() {
  const calls = useMcpCalls("", CALLS_POLL_MS);
  const now = useNow(CLOCK_MS);
  if (calls.data === undefined) {
    return <QueryFallback query={calls} label="the call status" count={1} />;
  }
  const last = calls.data.calls[0] ?? null;
  const text = lastCallText(last?.called_at ?? null, now);
  return (
    <p role="status" className="flex items-center gap-2 text-sm font-medium">
      {last === null ? (
        <Hourglass aria-hidden="true" className="size-4 text-muted-foreground" />
      ) : (
        <CircleCheck aria-hidden="true" className="size-4 text-success" />
      )}
      <span title={last === null ? undefined : formatUtc(last.called_at)}>
        {last === null || last.token_name === null ? text : `${text} · ${last.token_name}`}
      </span>
    </p>
  );
}

/** The number of the "Set up {client}" step; its own steps are lettered under it (R-18). */
const SETUP_STEP = 4;

/** 4, 0 → "4a"; 4, 2 → "4c". */
function subStep(parent: number, index: number): string {
  return `${String(parent)}${String.fromCharCode(97 + index)}`;
}

function ClientSteps({
  client,
  tab,
  token,
}: {
  client: ClientId;
  tab: McpTab;
  token: string | null;
}) {
  const steps = clientSteps(client, { endpoint: tab.endpoint, token });
  const label = CLIENTS.find((c) => c.id === client)?.label ?? client;
  // P13.28 (R-18): the client's steps sit inside step 4, so they are 4a, 4b, 4c, never a second 1, 2, 3
  return (
    <ol className="space-y-4" aria-label={`${label} steps`}>
      {steps.map((step, index) => (
        <li key={step.title} className="space-y-2 rounded-md border border-border p-3">
          <h3 className="font-semibold">
            {subStep(SETUP_STEP, index)}. {step.title}
          </h3>
          {step.text === undefined ? null : <p className="text-sm">{step.text}</p>}
          {step.download === undefined ? null : (
            <Button asChild>
              <a href={step.download.href} download={step.download.fileName}>
                <Download aria-hidden="true" />
                {step.download.label}
              </a>
            </Button>
          )}
          {step.code?.map((code) => (
            <CodeBlock key={code.label} code={code} />
          ))}
          {step.more === undefined ? null : (
            <details className="space-y-2 text-sm">
              <summary className="cursor-pointer font-medium">{step.more.summary}</summary>
              <p>{step.more.text}</p>
              {step.more.code.map((code) => (
                <CodeBlock key={code.label} code={code} />
              ))}
            </details>
          )}
          {step.check ? <CallStatus /> : null}
        </li>
      ))}
    </ol>
  );
}

/** The token right after creation: the only time it is shown (U-08). */
function ShownOnceToken({ issued, onDone }: { issued: McpIssuedToken; onDone: () => void }) {
  return (
    <div className="space-y-3">
      <Alert variant="warning" role="note">
        <TriangleAlert aria-hidden="true" />
        <AlertTitle>Copy this token now. You can&apos;t view it again.</AlertTitle>
        <AlertDescription>
          It is filled in the steps below. MIA keeps only a fingerprint of it.
        </AlertDescription>
      </Alert>
      <CodeBlock code={{ label: "Your new token", text: issued.token }} />
      <Button variant="outline" onClick={onDone}>
        Done, hide the token
      </Button>
    </div>
  );
}

/** Step 1 of the flow: where the agent runs (P13.21). */
function PlaceChoice({
  place,
  onChange,
}: {
  place: AgentPlace;
  onChange: (place: AgentPlace) => void;
}) {
  const id = useId();
  return (
    <fieldset className="space-y-2">
      <legend className="sr-only">Where your agent runs</legend>
      {PLACES.map((p) => (
        <label
          key={p.id}
          className="flex items-start gap-2 rounded-md border border-border p-3 text-sm has-[:checked]:border-primary"
        >
          <input
            type="radio"
            name={`${id}-place`}
            className="mt-1"
            checked={place === p.id}
            aria-describedby={`${id}-${p.id}`}
            onChange={() => {
              onChange(p.id);
            }}
          />
          <span>
            <span className="block font-medium">{p.label}</span>
            <span id={`${id}-${p.id}`} className="block text-muted-foreground">
              {p.hint}
            </span>
          </span>
        </label>
      ))}
    </fieldset>
  );
}

/**
 * Step 2: the client, as a segmented control (a choice, not page tabs). The checked segment uses the
 * V-19 active-segment pair: the lighter fill and a 2 px primary underline on the muted track.
 */
function ClientChoice({
  offered,
  client,
  onChange,
}: {
  offered: readonly (typeof CLIENTS)[number][];
  client: ClientId;
  onChange: (client: ClientId) => void;
}) {
  const id = useId();
  return (
    <fieldset>
      <legend className="sr-only">Client</legend>
      <div className="inline-flex flex-wrap gap-1 rounded-lg bg-muted p-[3px]">
        {offered.map((c) => (
          <label
            key={c.id}
            className="cursor-pointer rounded-md px-3 py-1 text-sm font-medium text-muted-foreground hover:text-foreground has-[:checked]:bg-segment-active has-[:checked]:text-foreground has-[:checked]:shadow-[inset_0_-2px_0_var(--color-primary)] has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring"
          >
            <input
              type="radio"
              name={`${id}-client`}
              className="sr-only"
              checked={client === c.id}
              onChange={() => {
                onChange(c.id);
              }}
            />
            {c.label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

/** Shown instead of steps 2-4 when the agent runs elsewhere and MIA has no public HTTPS address yet. */
function RemoteBlocker() {
  return (
    <Alert variant="warning" role="note">
      <TriangleAlert aria-hidden="true" />
      <AlertTitle className="line-clamp-none">
        Your agent runs on another computer, so MIA needs a public HTTPS address first.
      </AlertTitle>
      <AlertDescription>
        <p>Add it in Settings → General, then come back here to connect your agent.</p>
        <Link to="/settings/general" className="font-medium text-foreground underline">
          Set up remote access
        </Link>
      </AlertDescription>
    </Alert>
  );
}

/** Clients that normally run on the owner's own computer, not on the server (P13.27, R-11). */
const DESKTOP_CLIENTS: readonly ClientId[] = ["claude_desktop", "cursor"];

/**
 * A desktop client paired with "On this server" while MIA has no public HTTPS address (R-11): the
 * address in the steps works only on the server itself, so say how to reach it from a laptop.
 */
function DesktopOnServerWarning({ label }: { label: string }) {
  return (
    <Alert variant="warning" role="note" data-desktop-warning="">
      <TriangleAlert aria-hidden="true" />
      <AlertTitle className="line-clamp-none">
        {label} usually runs on your own computer.
      </AlertTitle>
      <AlertDescription>
        <p>
          The address below works only on this server. To connect from your computer, set a public
          HTTPS address in Settings → General and pick &quot;On another computer&quot;.
        </p>
        <Link to="/settings/general" className="font-medium text-foreground underline">
          Set up remote access
        </Link>
      </AlertDescription>
    </Alert>
  );
}

/**
 * The connect flow (P13.11, reordered in P13.21), shared by the Agents page and the setup wizard's agent
 * step: 1) where the agent runs, 2) the client, 3) a scoped token named after both, 4) only that client's
 * steps with the real endpoint and the new token filled in, ending with the first call arriving.
 */
export function ConnectTab({
  tab,
  issued,
  onIssued,
  onSignsIn,
  tryAsking = true,
}: {
  tab: McpTab;
  issued: McpIssuedToken | null;
  onIssued: (issued: McpIssuedToken | null) => void;
  /**
   * Whether the chosen client signs in to MIA with OAuth instead of a token (ChatGPT), so nothing here
   * waits for a token; the wizard's Finish setup reads it (P13 review r1).
   */
  onSignsIn?: (signsIn: boolean) => void;
  /** The Agents page ends with questions to try; the wizard's Done step has its own. */
  tryAsking?: boolean;
}) {
  const id = useId();
  const [place, setPlace] = useState<AgentPlace>(tab.public_url === null ? "server" : "remote");
  const [client, setClient] = useState<ClientId>("claude_desktop");
  const offered = clientsFor(place);
  const shown = offered.some((c) => c.id === client) ? client : "claude_desktop";
  const label = CLIENTS.find((c) => c.id === shown)?.label ?? shown;
  const blocked = place === "remote" && tab.public_url === null;
  const signsIn = !blocked && !usesToken(shown);
  const desktopOnServer =
    place === "server" && tab.public_url === null && DESKTOP_CLIENTS.includes(shown);
  useEffect(() => {
    onSignsIn?.(signsIn);
  }, [onSignsIn, signsIn]);
  return (
    <div className="space-y-6">
      <section className="space-y-3" aria-labelledby={`${id}-place`}>
        <h2 id={`${id}-place`} className="text-lg font-semibold">
          1. Where does your agent run?
        </h2>
        <PlaceChoice place={place} onChange={setPlace} />
        {blocked ? <RemoteBlocker /> : null}
      </section>
      {blocked ? null : (
        <>
          <section className="space-y-3" aria-labelledby={`${id}-client`}>
            <h2 id={`${id}-client`} className="text-lg font-semibold">
              2. Pick your client
            </h2>
            <ClientChoice
              offered={offered}
              client={shown}
              onChange={(next) => {
                setClient(next);
              }}
            />
            {desktopOnServer ? <DesktopOnServerWarning label={label} /> : null}
          </section>
          <section className="space-y-3" aria-labelledby={`${id}-token`}>
            <h2 id={`${id}-token`} className="text-lg font-semibold">
              3. Create an access token
            </h2>
            {!usesToken(shown) ? (
              <p className="text-sm">
                {label} signs in to MIA with your panel password instead of a token.
              </p>
            ) : issued === null ? (
              <TokenCreateForm
                key={`${shown}-${place}`}
                projects={tab.projects}
                defaultName={defaultTokenName(shown, place)}
                onCreated={(created) => {
                  onIssued(created);
                }}
              />
            ) : (
              <ShownOnceToken
                issued={issued}
                onDone={() => {
                  onIssued(null);
                }}
              />
            )}
          </section>
          <section className="space-y-3" aria-labelledby={`${id}-steps`}>
            <h2 id={`${id}-steps`} className="text-lg font-semibold">
              {SETUP_STEP}. Set up {label}
            </h2>
            <ClientSteps client={shown} tab={tab} token={issued?.token ?? null} />
          </section>
        </>
      )}
      {tryAsking ? (
        <section className="space-y-2" aria-labelledby={`${id}-try`}>
          <h2 id={`${id}-try`} className="text-lg font-semibold">
            Try asking
          </h2>
          <p className="text-sm text-muted-foreground">
            MIA stores the data; your agent does the math.
          </p>
          <ul className="list-disc space-y-1 pl-6 text-sm" aria-label="Try asking">
            {TRY_ASKING.map((prompt) => (
              <li key={prompt}>{prompt}</li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}
