// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import { CircleCheck, Download, Hourglass, TriangleAlert } from "lucide-react";
import { useEffect, useId, useState } from "react";

import type { McpIssuedToken, McpTab } from "@/api/client";
import { useMcpCalls, useSetupState } from "@/api/queries";
import { CopySnippet } from "@/components/copy-snippet";
import { QueryFallback } from "@/components/states";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { ageTitle } from "@/lib/time";
import {
  type AgentPlace,
  askedScopes,
  CLIENTS,
  PLACES,
  type ClientId,
  clientSteps,
  defaultTokenName,
  handOverPrompt,
  lastCallText,
  placeFor,
  placesFor,
  type StepCode,
  TRY_ASKING,
  usesToken,
} from "@/mcp/clients";
import type { Permission } from "@/mcp/requested";
import { TokenCreateForm } from "@/mcp/token-flow";

/** P24.79: shown above the token form when the agent's link asked for Suggest ad changes. */
export const PROPOSE_ASKED_NOTE =
  "Your agent asked to suggest ad changes. Each change still waits for your approval; agent-header never gets this permission.";

const CALLS_POLL_MS = 5_000;
const CLOCK_MS = 30_000;

/** Classes of every terminal block: foreground on muted, a pair the rendered-contrast e2e holds to AA. */
export const TERMINAL_CLASS =
  "rounded-md bg-muted p-3 font-mono text-xs text-foreground whitespace-pre-wrap focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";

/** A step's terminal block: the shared copy box (P24.63), a command unless the step says otherwise. */
export function CodeBlock({ code }: { code: StepCode }) {
  return <CopySnippet kind={code.kind ?? "command"} label={code.label} text={code.text} />;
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

/**
 * "Waiting for first call…" → "Last call N min ago", from the existing call log (`GET /api/mcp/calls`).
 * P24.94: it checks the client being set up, never the local agent: with a token just made it reads that
 * token's calls alone; before that, the newest call of any token but the local agent's helper tokens.
 */
function CallStatus({ tokenId, skip }: { tokenId: string | null; skip: ReadonlySet<string> }) {
  const calls = useMcpCalls(tokenId ?? "", CALLS_POLL_MS);
  const now = useNow(CLOCK_MS);
  if (calls.data === undefined) {
    return <QueryFallback query={calls} label="the call status" count={1} />;
  }
  const last =
    calls.data.calls.find((c) =>
      tokenId === null ? !skip.has(c.token_id ?? "") : c.token_id === tokenId,
    ) ?? null;
  const text = lastCallText(last?.called_at ?? null, now);
  return (
    <p role="status" className="flex items-center gap-2 text-sm font-medium">
      {last === null ? (
        <Hourglass aria-hidden="true" className="size-4 text-muted-foreground" />
      ) : (
        <CircleCheck aria-hidden="true" className="size-4 text-success" />
      )}
      <span title={last === null ? undefined : ageTitle(last.called_at)}>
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
  tokenId,
  replacesHelper = false,
}: {
  client: ClientId;
  tab: McpTab;
  token: string | null;
  /** The id of the token just made for this client, whose calls the check step reads (P24.94). */
  tokenId: string | null;
  replacesHelper?: boolean;
}) {
  // P24.94: the local agent's helper tokens are not the client being set up
  const helpers = new Set(tab.tokens.filter((t) => t.kind === "helper").map((t) => t.token_id));
  const steps = clientSteps(client, { endpoint: tab.endpoint, token, replacesHelper });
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
          {step.check ? <CallStatus tokenId={tokenId} skip={helpers} /> : null}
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
      <CopySnippet kind="secret" label="Your new token" text={issued.token} />
      <Button variant="outline" onClick={onDone}>
        Done, hide the token
      </Button>
    </div>
  );
}

/** Step 2 of the flow: where the agent runs; it follows the client and can be changed (P20.04, X-26). */
function PlaceChoice({
  offered,
  place,
  onChange,
}: {
  offered: readonly (typeof PLACES)[number][];
  place: AgentPlace;
  onChange: (place: AgentPlace) => void;
}) {
  const id = useId();
  return (
    <fieldset className="space-y-2">
      <legend className="sr-only">Where your agent runs</legend>
      {offered.map((p) => (
        <label
          key={p.id}
          className="flex items-start gap-2 rounded-md border border-border p-3 text-sm has-[:checked]:border-foreground"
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
 * Step 1: the client, as a segmented control (a choice, not page tabs). The checked segment uses the
 * V-19 active-segment pair: the lighter fill and a 2 px primary underline on the muted track.
 */
function ClientChoice({
  offered,
  client,
  onChange,
}: {
  offered: readonly (typeof CLIENTS)[number][];
  client: ClientId | null;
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

/**
 * "Hand over to your agent" (P24.06): one Copy button for a fixed prompt naming the MCP URL and the chosen
 * client. The prompt never holds a token (U-08), so it is shown in full before it is copied.
 */
function HandOver({ client, endpoint }: { client: ClientId; endpoint: string }) {
  const prompt = handOverPrompt(client, endpoint);
  return (
    <section className="space-y-3" aria-label="Hand over to your agent">
      <h2 className="text-lg font-semibold">Hand over to your agent</h2>
      {/* a quote, not a copy block: the endpoint's one copy block stays in the client's steps (V-26) */}
      <blockquote className="rounded-md bg-muted p-3 text-sm break-words whitespace-pre-wrap">
        {prompt}
      </blockquote>
      <Button
        variant="outline"
        size="sm"
        onClick={() => void navigator.clipboard.writeText(prompt)}
      >
        Copy hand-over prompt
      </Button>
    </section>
  );
}

/**
 * The connect flow (P13.11, reordered in P13.21 and P20.04), shared by the Agents page and the setup
 * wizard's agent step: 1) the client, 2) where it runs (inferred from the client, X-26), 3) a scoped token
 * named after both, 4) only that client's steps with the real endpoint and the new token filled in, ending
 * with the first call arriving. The public HTTPS address is asked for only when the chosen place needs it.
 */
export function ConnectTab({
  tab,
  issued,
  onIssued,
  onSignsIn,
  tryAsking = true,
  handOver = false,
  requested,
  initialClient = "claude_desktop",
  client: chosen,
  onClient,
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
  /** The Agents & access page offers the hand-over prompt after the client's steps (P24.06). */
  handOver?: boolean;
  /** P24.79: permissions the agent's link asked for (`/agents?permissions=propose`), preselected. */
  requested?: Permission[] | undefined;
  /**
   * The client picked when the tab opens. The wizard starts on Claude Desktop; the Agents page passes null
   * (P24.94): the owner picks, so no client looks set up that never was.
   */
  initialClient?: ClientId | null;
  /**
   * The picked client when the page keeps it (with `onClient`), so it survives a switch to another tab and
   * back while a just-made token is still on screen.
   */
  client?: ClientId | null;
  onClient?: (client: ClientId) => void;
}) {
  const id = useId();
  const [own, setOwn] = useState<ClientId | null>(initialClient);
  const client = onClient === undefined ? own : (chosen ?? null);
  const setClient = onClient ?? setOwn;
  const [place, setPlace] = useState<AgentPlace>(() =>
    placeFor(client ?? "claude_desktop", tab.public_url),
  );
  const offered = client === null ? [] : placesFor(client);
  const label = client === null ? "" : (CLIENTS.find((c) => c.id === client)?.label ?? client);
  const blocked = place === "remote" && tab.public_url === null;
  const signsIn = client !== null && !blocked && !usesToken(client);
  const asked = requested !== undefined && requested.length > 0 ? requested : null;
  const asksPropose = asked?.includes("propose") === true;
  const setup = useSetupState(tryAsking).data;
  // P24.83: a finished demo install offers the demo's own starter questions (one source:
  // mia.demo.questions via GET /api/setup), so the first try is answerable from the demo data.
  const prompts: readonly string[] =
    setup?.mode === "demo" && setup.demo.status === "done" && setup.starter_questions.length > 0
      ? setup.starter_questions.map((q) => q.text)
      : TRY_ASKING;
  useEffect(() => {
    onSignsIn?.(signsIn);
  }, [onSignsIn, signsIn]);
  return (
    <div className="space-y-6">
      <section className="space-y-3" aria-labelledby={`${id}-client`}>
        <h2 id={`${id}-client`} className="text-lg font-semibold">
          1. Pick your client
        </h2>
        <ClientChoice
          offered={CLIENTS}
          client={client}
          onChange={(next) => {
            setClient(next);
            setPlace(placeFor(next, tab.public_url));
          }}
        />
        {client === null ? (
          <p className="text-sm text-muted-foreground">
            Pick the client you want to connect; its steps follow here.
          </p>
        ) : null}
      </section>
      {client === null ? null : (
        <>
          <section className="space-y-3" aria-labelledby={`${id}-place`}>
            <h2 id={`${id}-place`} className="text-lg font-semibold">
              2. Where does it run?
            </h2>
            <PlaceChoice offered={offered} place={place} onChange={setPlace} />
            {blocked ? <RemoteBlocker /> : null}
          </section>
          {blocked ? null : (
            <>
              <section className="space-y-3" aria-labelledby={`${id}-token`}>
                <h2 id={`${id}-token`} className="text-lg font-semibold">
                  3. Create an access token
                </h2>
                {!usesToken(client) ? (
                  <p className="text-sm">
                    {label} signs in to MIA with your panel password instead of a token.
                  </p>
                ) : issued === null ? (
                  <>
                    {asksPropose ? (
                      <Alert role="note">
                        <AlertDescription>{PROPOSE_ASKED_NOTE}</AlertDescription>
                      </Alert>
                    ) : null}
                    <TokenCreateForm
                      key={`${client}-${place}`}
                      projects={tab.projects}
                      presets={tab.presets}
                      defaultPreset={tab.default_preset}
                      defaultName={defaultTokenName(client, place)}
                      {...(asked === null ? {} : { initialScopes: askedScopes(tab, asked) })}
                      onCreated={(created) => {
                        onIssued(created);
                      }}
                    />
                  </>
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
                <ClientSteps
                  client={client}
                  tab={tab}
                  token={issued?.token ?? null}
                  tokenId={issued?.info.token_id ?? null}
                  replacesHelper={asksPropose}
                />
              </section>
              {handOver ? <HandOver client={client} endpoint={tab.endpoint} /> : null}
            </>
          )}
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
            {prompts.map((prompt) => (
              <li key={prompt}>{prompt}</li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}
