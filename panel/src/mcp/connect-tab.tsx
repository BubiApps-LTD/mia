// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import { CircleCheck, Hourglass, TriangleAlert } from "lucide-react";
import { useEffect, useId, useState } from "react";

import type { McpIssuedToken, McpTab } from "@/api/client";
import { useMcpCalls } from "@/api/queries";
import { QueryFallback } from "@/components/states";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { formatUtc } from "@/connections/shared";
import {
  CLIENTS,
  type ClientId,
  clientSteps,
  lastCallText,
  type StepCode,
  TOKEN_PLACEHOLDER,
  TRY_ASKING,
} from "@/mcp/clients";
import { TokenCreateForm } from "@/mcp/token-flow";

const CALLS_POLL_MS = 5_000;
const CLOCK_MS = 30_000;

/** Classes of every terminal block: foreground on muted, a pair the rendered-contrast e2e holds to AA. */
export const TERMINAL_CLASS =
  "overflow-x-auto rounded-md bg-muted p-3 font-mono text-xs break-all whitespace-pre-wrap text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";

/** A terminal block with a Copy button; the button copies exactly the shown text. */
export function CodeBlock({ code }: { code: StepCode }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between gap-2">
        <span className="text-sm font-medium">{code.label}</span>
        <Button
          size="sm"
          variant="outline"
          aria-label={`Copy ${code.label}`}
          onClick={() => {
            void navigator.clipboard.writeText(code.text).then(() => {
              setCopied(true);
            });
          }}
        >
          {copied ? "Copied" : "Copy"}
        </Button>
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

function ClientSteps({
  client,
  tab,
  token,
}: {
  client: ClientId;
  tab: McpTab;
  token: string | null;
}) {
  const steps = clientSteps(client, {
    endpoint: tab.endpoint,
    token,
    publicUrl: tab.public_url,
  });
  const label = CLIENTS.find((c) => c.id === client)?.label ?? client;
  return (
    <ol className="space-y-4" aria-label={`${label} steps`}>
      {steps.map((step, index) => (
        <li key={step.title} className="space-y-2 rounded-md border border-border p-3">
          <h3 className="font-semibold">
            {String(index + 1)}. {step.title}
          </h3>
          {step.text === undefined ? null : <p className="text-sm">{step.text}</p>}
          {step.code?.map((code) => (
            <CodeBlock key={code.label} code={code} />
          ))}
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

/**
 * The "Connect a client" tab (P13.11): create a token, pick the client, follow its numbered steps with
 * the real endpoint and the new token, see the first call arrive, then try a question.
 */
export function ConnectTab({
  tab,
  issued,
  onIssued,
}: {
  tab: McpTab;
  issued: McpIssuedToken | null;
  onIssued: (issued: McpIssuedToken | null) => void;
}) {
  const id = useId();
  const [client, setClient] = useState<ClientId>("claude_desktop");
  return (
    <div className="space-y-6">
      <section className="space-y-2" aria-labelledby={`${id}-endpoint`}>
        <h2 id={`${id}-endpoint`} className="text-lg font-semibold">
          Endpoint
        </h2>
        <CodeBlock code={{ label: "MCP endpoint", text: tab.endpoint }} />
        {tab.public_url === null ? (
          <Alert variant="info" role="note">
            <AlertTitle>Right now your agent can connect only from this server.</AlertTitle>
            <AlertDescription>
              <p>To use ChatGPT or an agent on another computer, add a public HTTPS address.</p>
              <Link to="/settings/general" className="font-medium text-foreground underline">
                Set up remote access
              </Link>
            </AlertDescription>
          </Alert>
        ) : null}
      </section>
      <section className="space-y-3" aria-labelledby={`${id}-token`}>
        <h2 id={`${id}-token`} className="text-lg font-semibold">
          Access token
        </h2>
        {issued === null ? (
          <>
            <p className="text-sm text-muted-foreground">
              Create a token for this agent. The steps below show {TOKEN_PLACEHOLDER} until you do.
            </p>
            <TokenCreateForm
              projects={tab.projects}
              defaultName="My laptop"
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
      <section className="space-y-3" aria-labelledby={`${id}-client`}>
        <h2 id={`${id}-client`} className="text-lg font-semibold">
          Your client
        </h2>
        <Tabs
          value={client}
          onValueChange={(value) => {
            setClient(value as ClientId);
          }}
        >
          <TabsList aria-label="Client" className="h-auto flex-wrap">
            {CLIENTS.map((c) => (
              <TabsTrigger key={c.id} value={c.id}>
                {c.label}
              </TabsTrigger>
            ))}
          </TabsList>
          {CLIENTS.map((c) => (
            <TabsContent key={c.id} value={c.id}>
              <ClientSteps client={c.id} tab={tab} token={issued?.token ?? null} />
            </TabsContent>
          ))}
        </Tabs>
      </section>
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
    </div>
  );
}
