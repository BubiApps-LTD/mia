// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { ArrowLeft, ChevronDown, ExternalLink, Lock, Share2 } from "lucide-react";
import { type SyntheticEvent, useId, useState } from "react";

import type {
  CardError,
  ConnectionTestResult,
  CredentialField,
  DiscoveredPartInfo,
  SourceCard,
} from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { CONNECTIONS_QUERY_KEY, SOURCES_QUERY_KEY, useProjects } from "@/api/queries";
import { ErrorText, Field } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { SignInSection } from "@/connections/connection-page";
import { expiryText } from "@/connections/shared";
import { SELECT_CLASS, SELECTOR_LABELS, useProjectUpdate } from "@/projects/shared";
import { credentialLabel } from "@/sources/field-label";
import { ProviderMark } from "@/sources/provider-mark";
import { connectedOf, isProviderId, LEVEL_TEXT } from "@/sources/shared";
import { TEXTAREA_CLASS } from "@/theme/controls";

type Step = "connect" | "assign" | "done";

const STEPS: readonly { id: Step; label: string }[] = [
  { id: "connect", label: "Connect" },
  { id: "assign", label: "Assign" },
  { id: "done", label: "Done" },
];

function useSourcesRefresh() {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: SOURCES_QUERY_KEY });
    void queryClient.invalidateQueries({ queryKey: CONNECTIONS_QUERY_KEY, exact: true });
  };
}

/**
 * One provider's dialog, opened from its catalog tile (P13.07, ADR-0035). A source without a saved
 * connection opens on Connect → Assign → Done: only the required fields are visible, "How to get the
 * key" and "More options" (the connection name and the optional fields) are collapsed, and saving tests
 * the credential. A connected source opens in Manage mode instead, never a second Connect; a shared source
 * can still add another account from there. With a project the Assign step marks the parts that belong
 * to it (U-09); without one (Connections) a project-only source asks which project owns it.
 */
export function ProviderDialog({
  card,
  projectId,
  onClose,
}: {
  card: SourceCard;
  projectId: string | null;
  onClose: () => void;
}) {
  const connected = connectedOf(card);
  const [mode, setMode] = useState<"connect" | "manage">(
    connected.length > 0 ? "manage" : "connect",
  );
  const [step, setStep] = useState<Step>("connect");
  const [connectionId, setConnectionId] = useState<string | null>(null);
  const shared = card.connection_level === "account";
  const level = LEVEL_TEXT[card.connection_level];

  const title = mode === "manage" ? `Manage ${card.display_name}` : `Connect ${card.display_name}`;
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader className="flex-row items-center gap-3 text-left">
          {isProviderId(card.source) ? <ProviderMark provider={card.source} /> : null}
          <div className="space-y-1">
            <DialogTitle>{title}</DialogTitle>
            <DialogDescription className="flex items-center gap-1.5">
              {shared ? (
                <Share2 aria-hidden="true" className="size-3.5" />
              ) : (
                <Lock aria-hidden="true" className="size-3.5" />
              )}
              {level.legend}
            </DialogDescription>
          </div>
        </DialogHeader>
        {mode === "manage" ? (
          <ManageView
            card={card}
            projectId={projectId}
            onConnectAnother={
              // A project-only source in a project has its one key; elsewhere another can be added.
              shared || projectId === null
                ? () => {
                    setMode("connect");
                    setStep("connect");
                  }
                : null
            }
          />
        ) : (
          <>
            <StepList current={step} withAssign={projectId !== null} />
            {step === "connect" ? (
              <ConnectStep
                card={card}
                projectId={projectId}
                connectionId={connectionId}
                onSaved={setConnectionId}
                onPassed={() => {
                  setStep(projectId === null ? "done" : "assign");
                }}
              />
            ) : step === "assign" && connectionId !== null && projectId !== null ? (
              <div className="space-y-3">
                <p className="text-sm">
                  Mark what belongs to this project. You can change it later on the Sources tab.
                </p>
                <ConnectionChecks
                  card={card}
                  connectionId={connectionId}
                  projectId={projectId}
                  withTest={false}
                />
                <DialogFooter>
                  <Button
                    onClick={() => {
                      setStep("done");
                    }}
                  >
                    Continue
                  </Button>
                </DialogFooter>
              </div>
            ) : (
              <DoneView card={card} connectionId={connectionId} onClose={onClose} />
            )}
          </>
        )}
        <div>
          <Button variant="ghost" size="sm" onClick={onClose}>
            <ArrowLeft aria-hidden="true" />
            Back to sources
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function StepList({ current, withAssign }: { current: Step; withAssign: boolean }) {
  const steps = STEPS.filter((s) => withAssign || s.id !== "assign");
  const index = steps.findIndex((s) => s.id === current);
  return (
    <ol aria-label="Steps" className="flex flex-wrap items-center gap-2 text-sm">
      {steps.map((s, i) => (
        <li
          key={s.id}
          aria-current={i === index ? "step" : undefined}
          className={i === index ? "font-semibold" : "text-muted-foreground"}
        >
          <span className="mr-1 inline-flex size-5 items-center justify-center rounded-sm border border-border text-xs">
            {String(i + 1)}
          </span>
          {s.label}
          {i < steps.length - 1 ? (
            <span aria-hidden="true" className="ml-2 text-muted-foreground">
              →
            </span>
          ) : null}
        </li>
      ))}
    </ol>
  );
}

function Guide({ card }: { card: SourceCard }) {
  const [open, setOpen] = useState(false);
  return (
    <Collapsible open={open} onOpenChange={setOpen} className="rounded-md border border-border">
      <CollapsibleTrigger asChild>
        <button
          type="button"
          className="flex w-full items-center justify-between gap-2 rounded-md px-3 py-2 text-left text-sm font-medium focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
        >
          <span className="flex items-center gap-2">
            <ChevronDown
              aria-hidden="true"
              className={open ? "size-4 transition-transform" : "size-4 -rotate-90"}
            />
            How to get the key
          </span>
          {card.setup_minutes === null ? null : (
            <span className="text-xs font-normal text-muted-foreground">
              About {String(card.setup_minutes)} min
            </span>
          )}
        </button>
      </CollapsibleTrigger>
      <CollapsibleContent className="space-y-2 border-t border-border px-3 py-2">
        {card.guide.length === 0 ? null : (
          <ol className="list-decimal space-y-1 pl-5 text-sm">
            {card.guide.map((step, index) => (
              <li key={index}>
                {step.text}{" "}
                {step.url === null ? null : (
                  <a
                    href={step.url}
                    target="_blank"
                    rel="noreferrer noopener"
                    className="inline-flex items-center gap-1 underline"
                  >
                    Open the console<span className="sr-only"> for step {String(index + 1)}</span>
                    <ExternalLink aria-hidden="true" className="size-3" />
                  </a>
                )}
              </li>
            ))}
          </ol>
        )}
        <p className="text-sm">
          {card.guides.map((url, index) => (
            <a
              key={url}
              href={url}
              target="_blank"
              rel="noreferrer noopener"
              className="mr-3 underline"
            >
              Official setup guide{card.guides.length > 1 ? ` ${String(index + 1)}` : ""}
            </a>
          ))}
        </p>
      </CollapsibleContent>
    </Collapsible>
  );
}

function CredentialInput({
  field,
  id,
  hintId,
  value,
  onChange,
}: {
  field: CredentialField;
  id: string;
  hintId: string | undefined;
  value: string;
  onChange: (value: string) => void;
}) {
  if (field.options !== null) {
    return (
      <select
        id={id}
        aria-describedby={hintId}
        className={SELECT_CLASS}
        value={value}
        onChange={(event) => {
          onChange(event.target.value);
        }}
      >
        <option value="">Choose…</option>
        {field.options.map((option) => (
          <option key={option} value={option}>
            {option}
          </option>
        ))}
      </select>
    );
  }
  if (field.multiline) {
    return (
      <textarea
        id={id}
        aria-describedby={hintId}
        rows={5}
        autoComplete="off"
        spellCheck={false}
        className={`${TEXTAREA_CLASS} font-mono text-xs`}
        value={value}
        onChange={(event) => {
          onChange(event.target.value);
        }}
      />
    );
  }
  return (
    <Input
      id={id}
      type={field.secret ? "password" : "text"}
      aria-describedby={hintId}
      autoComplete="off"
      spellCheck={false}
      value={value}
      onChange={(event) => {
        onChange(event.target.value);
      }}
    />
  );
}

function CredentialFields({
  fields,
  values,
  onChange,
}: {
  fields: CredentialField[];
  values: Record<string, string>;
  onChange: (values: Record<string, string>) => void;
}) {
  return fields.map((f) => (
    <Field
      key={f.name}
      label={credentialLabel(f)}
      {...(f.description === null ? {} : { hint: f.description })}
    >
      {(id, hintId) => (
        <CredentialInput
          field={f}
          id={id}
          hintId={hintId}
          value={values[f.name] ?? ""}
          onChange={(value) => {
            onChange({ ...values, [f.name]: value });
          }}
        />
      )}
    </Field>
  ));
}

/**
 * Connect: the form generated from the connector's credential schema, then the test. The values are
 * cleared once sent and never shown again (U-08). A failed test keeps the saved connection; the next
 * attempt replaces its credential instead of creating a second connection.
 */
function ConnectStep({
  card,
  projectId,
  connectionId,
  onSaved,
  onPassed,
}: {
  card: SourceCard;
  projectId: string | null;
  connectionId: string | null;
  onSaved: (connectionId: string) => void;
  onPassed: () => void;
}) {
  const client = useApi();
  const refresh = useSourcesRefresh();
  const projects = useProjects(card.connection_level === "project" && projectId === null);
  const [owner, setOwner] = useState("");
  const [name, setName] = useState(card.display_name);
  const [values, setValues] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [failure, setFailure] = useState<CardError | null>(null);
  const [busy, setBusy] = useState(false);
  const required = card.credential_fields.filter((f) => f.required);
  const optional = card.credential_fields.filter((f) => !f.required);
  const oauth = card.auth_type === "oauth2_user";
  const askOwner = card.connection_level === "project" && projectId === null;
  const ownerId = projectId ?? owner;

  async function save(): Promise<string | null> {
    if (connectionId !== null) {
      const { data, error: refused } = await client.PUT(
        "/api/connections/{connection_id}/credential",
        { params: { path: { connection_id: connectionId } }, body: { values } },
      );
      if (data === undefined) {
        setError(errorMessage(refused, "The credential could not be saved."));
        return null;
      }
      return connectionId;
    }
    const { data, error: refused } = await client.POST("/api/sources/{source}/connections", {
      params: { path: { source: card.source } },
      body: {
        display_name: name.trim(),
        values,
        ...(card.connection_level === "project" ? { project_id: ownerId } : {}),
      },
    });
    if (data === undefined) {
      setError(errorMessage(refused, "The connection could not be saved."));
      return null;
    }
    onSaved(data.connection.connection_id);
    return data.connection.connection_id;
  }

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    setFailure(null);
    const empty = [
      ...(askOwner && owner === "" ? ["Project"] : []),
      ...required.filter((f) => (values[f.name] ?? "").trim() === "").map((f) => f.title),
      ...(name.trim() === "" ? ["Connection name"] : []),
    ];
    if (empty.length > 0) {
      setError(`Fill in: ${empty.join(", ")}.`);
      return;
    }
    setBusy(true);
    const saved = await save();
    if (saved === null) {
      setBusy(false);
      return;
    }
    setValues({});
    refresh();
    if (oauth) {
      // The token comes from the browser sign-in; the test runs once it is there.
      setBusy(false);
      onPassed();
      return;
    }
    const { data, error: refused } = await client.POST("/api/connections/{connection_id}/test", {
      params: { path: { connection_id: saved } },
    });
    setBusy(false);
    refresh();
    if (data === undefined) {
      setError(errorMessage(refused, "The connection was saved but could not be tested."));
      return;
    }
    if (data.ok) {
      onPassed();
      return;
    }
    setFailure(data.error);
  }

  return (
    <form
      className="space-y-3"
      onSubmit={(event) => void submit(event)}
      noValidate
      aria-label={`Connect ${card.display_name}`}
      data-provider-form={card.source}
    >
      {card.notice === null ? null : (
        <p className="rounded-md border border-border bg-muted p-3 text-sm">
          <strong>Before you start:</strong> {card.notice}
        </p>
      )}
      {askOwner ? (
        <Field label="Project" hint="A project-only source belongs to one project.">
          {(id, hintId) => (
            <select
              id={id}
              aria-describedby={hintId}
              className={SELECT_CLASS}
              value={owner}
              onChange={(event) => {
                setOwner(event.target.value);
              }}
            >
              <option value="">Choose…</option>
              {(projects.data ?? []).map((p) => (
                <option key={p.project_id} value={p.project_id}>
                  {p.name}
                </option>
              ))}
            </select>
          )}
        </Field>
      ) : null}
      <CredentialFields fields={required} values={values} onChange={setValues} />
      <Guide card={card} />
      <Collapsible>
        <CollapsibleTrigger asChild>
          <Button type="button" variant="ghost" size="sm" className="px-0">
            <ChevronDown
              aria-hidden="true"
              className="transition-transform [[data-state=closed]>&]:-rotate-90"
            />
            More options
          </Button>
        </CollapsibleTrigger>
        <CollapsibleContent className="space-y-3 pt-2">
          {connectionId === null ? (
            <Field
              label="Connection name"
              hint="How the panel and your agent refer to this connection."
            >
              {(id, hintId) => (
                <Input
                  id={id}
                  aria-describedby={hintId}
                  value={name}
                  onChange={(event) => {
                    setName(event.target.value);
                  }}
                />
              )}
            </Field>
          ) : null}
          <CredentialFields fields={optional} values={values} onChange={setValues} />
        </CollapsibleContent>
      </Collapsible>
      <p className="flex items-center gap-2 text-sm text-muted-foreground">
        <Lock aria-hidden="true" className="size-4" />
        Credentials are encrypted on your server and never shown again.
      </p>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      {failure === null ? null : (
        <>
          <FailureText error={failure} />
          <p className="text-sm">
            The connection is saved; enter a corrected credential and test again.
          </p>
        </>
      )}
      <DialogFooter>
        <Button type="submit" disabled={busy}>
          {oauth ? "Save and continue" : "Test and save"}
        </Button>
      </DialogFooter>
    </form>
  );
}

function DoneView({
  card,
  connectionId,
  onClose,
}: {
  card: SourceCard;
  connectionId: string | null;
  onClose: () => void;
}) {
  const oauth = card.auth_type === "oauth2_user";
  return (
    <div className="space-y-3" role="status">
      <p className="font-medium">
        {oauth
          ? `${card.display_name} is saved. Sign in to finish.`
          : `${card.display_name} is connected. The first sync starts on its schedule.`}
      </p>
      {oauth && connectionId !== null ? (
        <SignInSection connectionId={connectionId} source={card.source} />
      ) : null}
      <DialogFooter>
        {connectionId === null ? null : (
          <Button variant="outline" asChild>
            <Link to="/connections/$connectionId" params={{ connectionId }}>
              Open the connection
            </Link>
          </Button>
        )}
        <Button onClick={onClose}>Done</Button>
      </DialogFooter>
    </div>
  );
}

/** Manage: the saved connections of a connected source, their test and what belongs to the project. */
function ManageView({
  card,
  projectId,
  onConnectAnother,
}: {
  card: SourceCard;
  projectId: string | null;
  onConnectAnother: (() => void) | null;
}) {
  const connections = card.connections;
  const [connectionId, setConnectionId] = useState(
    connectedOf(card)[0]?.connection_id ?? connections[0]?.connection_id ?? "",
  );
  const current = connections.find((c) => c.connection_id === connectionId);
  return (
    <div className="space-y-3">
      {connections.length > 1 ? (
        <Field label="Connection">
          {(id) => (
            <select
              id={id}
              className={SELECT_CLASS}
              value={connectionId}
              onChange={(event) => {
                setConnectionId(event.target.value);
              }}
            >
              {connections.map((c) => (
                <option key={c.connection_id} value={c.connection_id}>
                  {c.display_name}
                  {c.credential_set ? "" : " (no credential)"}
                </option>
              ))}
            </select>
          )}
        </Field>
      ) : null}
      {current === undefined ? null : (
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
          <dt className="text-muted-foreground">Connection</dt>
          <dd>{current.display_name}</dd>
          <dt className="text-muted-foreground">Status</dt>
          <dd>{current.status}</dd>
          <dt className="text-muted-foreground">Token</dt>
          <dd>{expiryText(current.expires_at)}</dd>
        </dl>
      )}
      {current === undefined ? null : projectId === null ? (
        <ConnectionTest connectionId={current.connection_id} />
      ) : (
        <ConnectionChecks
          key={current.connection_id}
          card={card}
          connectionId={current.connection_id}
          projectId={projectId}
          withTest
        />
      )}
      <DialogFooter>
        {onConnectAnother === null ? null : (
          <Button variant="outline" onClick={onConnectAnother}>
            Connect another
          </Button>
        )}
        {current === undefined ? null : (
          <Button variant="outline" asChild>
            <Link to="/connections/$connectionId" params={{ connectionId: current.connection_id }}>
              Open the connection
            </Link>
          </Button>
        )}
      </DialogFooter>
    </div>
  );
}

function FailureText({ error }: { error: CardError }) {
  return (
    <div role="alert" className="space-y-1 text-sm">
      <p className="font-medium text-destructive">{error.reason}</p>
      {error.fix_url === null ? null : (
        <a href={error.fix_url} target="_blank" rel="noreferrer noopener" className="underline">
          How to fix this
        </a>
      )}
    </div>
  );
}

function TestOutcome({ test }: { test: ConnectionTestResult | null }) {
  if (test === null) return null;
  if (test.ok) {
    return (
      <p role="status" className="text-sm">
        Connection works. {test.message}
      </p>
    );
  }
  return test.error === null ? null : <FailureText error={test.error} />;
}

function useConnectionTest(connectionId: string) {
  const client = useApi();
  const refresh = useSourcesRefresh();
  const [test, setTest] = useState<ConnectionTestResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function run() {
    setError(null);
    setBusy(true);
    const { data, error: failure } = await client.POST("/api/connections/{connection_id}/test", {
      params: { path: { connection_id: connectionId } },
    });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The connection could not be tested."));
      return;
    }
    setTest(data);
    refresh();
  }
  return { test, error, busy, run };
}

function ConnectionTest({ connectionId }: { connectionId: string }) {
  const { test, error, busy, run } = useConnectionTest(connectionId);
  return (
    <div className="space-y-2">
      <Button variant="outline" disabled={busy} onClick={() => void run()}>
        Test the connection
      </Button>
      <TestOutcome test={test} />
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </div>
  );
}

/** Test, discovery and marking the project's parts for a saved connection (the Assign step). */
function ConnectionChecks({
  card,
  connectionId,
  projectId,
  withTest,
}: {
  card: SourceCard;
  connectionId: string;
  projectId: string;
  withTest: boolean;
}) {
  const client = useApi();
  const updateProject = useProjectUpdate();
  const tester = useConnectionTest(connectionId);
  const captionId = useId();
  const [parts, setParts] = useState<DiscoveredPartInfo[] | null>(null);
  const [discoveryError, setDiscoveryError] = useState<CardError | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function discover() {
    setError(null);
    setBusy(true);
    const { data, error: failure } = await client.POST(
      "/api/connections/{connection_id}/discover",
      { params: { path: { connection_id: connectionId } } },
    );
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "Discovery could not run."));
      return;
    }
    setParts(data.ok ? data.parts : null);
    setDiscoveryError(data.error);
  }

  async function mark(part: DiscoveredPartInfo) {
    setError(null);
    const { data, error: failure } = await client.POST("/api/projects/{project_id}/bindings", {
      params: { path: { project_id: projectId } },
      body: {
        connection_id: connectionId,
        selector_type: part.selector_type as keyof typeof SELECTOR_LABELS,
        selector_value: part.selector_value,
      },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The part could not be marked for this project."));
      return;
    }
    updateProject(data);
    setParts(
      (parts ?? []).map((p) =>
        p === part ? { ...p, project_id: projectId, project_name: data.project.name } : p,
      ),
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        {withTest ? (
          <Button
            variant="outline"
            disabled={busy || tester.busy}
            onClick={() => void tester.run()}
          >
            Test the connection
          </Button>
        ) : null}
        <Button variant="outline" disabled={busy} onClick={() => void discover()}>
          Discover accounts and apps
        </Button>
      </div>
      <TestOutcome test={tester.test} />
      {tester.error === null ? null : <ErrorText>{tester.error}</ErrorText>}
      {discoveryError === null ? null : <FailureText error={discoveryError} />}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      {parts === null ? null : parts.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          {card.display_name} shows nothing to this credential yet.
        </p>
      ) : (
        <table className="w-full text-left text-sm" aria-describedby={captionId}>
          <caption id={captionId} className="sr-only">
            What the {card.display_name} credential sees
          </caption>
          <thead>
            <tr className="border-b border-border">
              <th scope="col" className="py-2">
                Name
              </th>
              <th scope="col">Part</th>
              <th scope="col">ID</th>
              <th scope="col">Project</th>
            </tr>
          </thead>
          <tbody>
            {parts.map((part) => (
              <tr
                key={`${part.selector_type}/${part.selector_value}`}
                className="border-b border-border"
              >
                <td className="py-2">{part.label}</td>
                <td>
                  {part.selector_type in SELECTOR_LABELS
                    ? SELECTOR_LABELS[part.selector_type as keyof typeof SELECTOR_LABELS]
                    : part.selector_type}
                </td>
                <td className="font-mono">{part.selector_value}</td>
                <td>
                  {part.project_id === projectId ? (
                    "This project"
                  ) : part.project_id !== null ? (
                    (part.project_name ?? part.project_id)
                  ) : (
                    <Button
                      size="sm"
                      variant="outline"
                      aria-label={`Mark ${part.label} for this project`}
                      onClick={() => void mark(part)}
                    >
                      Mark for this project
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
