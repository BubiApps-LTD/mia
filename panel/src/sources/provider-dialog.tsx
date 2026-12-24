// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { ChevronDown, CircleCheck, ExternalLink, LoaderCircle, Lock, Share2 } from "lucide-react";
import { type SyntheticEvent, useEffect, useId, useRef, useState } from "react";

import type {
  BindingCreate,
  CardError,
  ConnectionTestResult,
  CredentialField,
  DiscoveredPartInfo,
  DuplicateConnection,
  SourceCard,
} from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import {
  CONNECTIONS_QUERY_KEY,
  PROJECTS_QUERY_KEY,
  SOURCES_QUERY_KEY,
  useConnection,
  useProjects,
} from "@/api/queries";
import { ErrorText, Field } from "@/components/form";
import { ListPager, ListSearch, NoMatches } from "@/components/list-search";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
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
import { keyWorksText } from "@/connections/feeds";
import { FailureText, StatusBadge, SyncNowButton, TestOutcome } from "@/connections/parts";
import { expiryText, useConnectionUpdate } from "@/connections/shared";
import { SyncEveryControl } from "@/connections/sync-every";
import { firstSyncText, keyState, testBlockedText } from "@/connections/state";
import { useSearchPages } from "@/hooks/use-search-pages";
import { formatAccountId } from "@/lib/ad-account";
import { SELECT_CLASS, SELECTOR_LABELS, useProjectUpdate } from "@/projects/shared";
import { credentialLabel } from "@/sources/field-label";
import { ProviderMark } from "@/sources/provider-mark";
import { connectedOf, isProviderId, LEVEL_TEXT } from "@/sources/shared";
import { TEXTAREA_CLASS } from "@/theme/controls";
import {
  Table,
  TableHeader,
  TableBody,
  TableRow,
  TableHead,
  TableCell,
  TableCaption,
} from "@/components/ui/table";

/** `connected`: the short-lived inline result of a key source that needs no Assign (P11.17). */
type Step = "connect" | "assign" | "connected" | "done";

const STEPS: readonly { id: Step; label: string }[] = [
  { id: "connect", label: "Connect" },
  { id: "assign", label: "Assign" },
  { id: "done", label: "Done" },
];

/**
 * Refetches what a saved connection changes; the promise settles once the shown lists have their new
 * data, so the dialog can close onto a list that already has the source (P11.17).
 */
function useSourcesRefresh(): () => Promise<void> {
  const queryClient = useQueryClient();
  return async () => {
    const refetched = Promise.all([
      queryClient.invalidateQueries({ queryKey: SOURCES_QUERY_KEY }),
      queryClient.invalidateQueries({ queryKey: CONNECTIONS_QUERY_KEY, exact: true }),
      // R-01: the project list and each project's detail (not exact) carry the bindings and the
      // project-only connections, so Done and the wizard rail count the source just connected
      queryClient.invalidateQueries({ queryKey: PROJECTS_QUERY_KEY }),
    ]);
    // a refetch that fails is retried with back-off; the dialog does not wait for that
    let timer = 0;
    await Promise.race([
      refetched,
      new Promise<void>((resolve) => {
        timer = window.setTimeout(resolve, REFRESH_WAIT_MS);
      }),
    ]);
    window.clearTimeout(timer);
  };
}

/** The longest "Saving…" waits for the lists behind the dialog before it moves on (P11.17). */
export const REFRESH_WAIT_MS = 3000;

/** How long the inline "Connected · key works" result shows before the dialog closes (P11.17). */
export const CONNECTED_CLOSE_MS = 1000;

/**
 * One provider's dialog, opened from its catalog tile (P13.07, ADR-0035). A source without a saved
 * connection opens on Connect → Assign → Done: only the required fields are visible, "How to get the
 * key" and "More options" (the connection name and the optional fields) are collapsed, and saving tests
 * the credential. A connected source opens in Manage mode instead, never a second Connect; a shared source
 * can still add another account from there. With a project the Assign step of a shared source marks
 * the parts that belong to it (U-09) and Continue waits until one is assigned; a project-only source
 * skips it, because everything its key reads belongs to its project (ADR-0021; P13.20, V-04). Without
 * a project (Connections) a project-only source asks which project owns it. An OAuth source skips Assign
 * too: discovery needs the browser sign-in on Done, and assigning follows on the connection page the
 * sign-in returns to, or in Manage.
 *
 * P11.17 (pilot friction): "Test and save" is one click with a visible result. A key source that needs
 * no Assign shows "Connected · key works" with its mark for `CONNECTED_CLOSE_MS` and the dialog closes
 * by itself onto a list that already has the source; a shared source goes on to Assign instead. A
 * project-only source of a project keeps one connection: Manage offers "Replace key" for the connection
 * it shows, and saving over an existing one asks first, then replaces that connection's credential.
 */
export function ProviderDialog({
  card,
  projectId,
  onClose,
  initialConnectionId,
}: {
  card: SourceCard;
  projectId: string | null;
  onClose: () => void;
  /** Manage opens on this connection (a row of the project's Sources tab). */
  initialConnectionId?: string;
}) {
  const connected = connectedOf(card);
  const [mode, setMode] = useState<"connect" | "manage">(
    connected.length > 0 ? "manage" : "connect",
  );
  const [step, setStep] = useState<Step>("connect");
  const [connectionId, setConnectionId] = useState<string | null>(null);
  // P11.17 review: "Replace key" replaces the connection Manage shows, not the project's first one
  const [replacing, setReplacing] = useState<string | null>(null);
  const [assigned, setAssigned] = useState(false);
  const [testedKey, setTestedKey] = useState(false);
  const shared = card.connection_level === "account";
  const level = LEVEL_TEXT[card.connection_level];
  const oauth = card.auth_type === "oauth2_user";
  const hasServiceAccount =
    oauth && card.credential_fields.some((f) => f.name === "service_account_json");
  const [authMode, setAuthMode] = useState<"service_account" | "oauth">(
    hasServiceAccount ? "service_account" : "oauth",
  );
  const needsBrowserSignIn = oauth && !(hasServiceAccount && authMode === "service_account");
  // An OAuth source can't discover anything before its browser sign-in, which leaves the panel and comes
  // back on the connection page; a service account key tests right away and can assign immediately.
  const withAssign = projectId !== null && shared && (!needsBrowserSignIn || testedKey);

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
        {card.verification === "docs" ? (
          // ADR-0033: no real account has checked this connector yet; the card says so up front
          <p className="rounded-md border border-border p-3 text-sm" data-verification="docs">
            <strong>Docs-verified:</strong> checked against the official API documentation, not yet
            on a real account. If your account answers differently, a connector report on GitHub
            fixes it.
          </p>
        ) : null}
        {mode === "manage" ? (
          <ManageView
            card={card}
            projectId={projectId}
            initialConnectionId={initialConnectionId}
            onDone={onClose}
            onConnectAnother={
              // A project-only source in a project has its one key; elsewhere another can be added.
              shared || projectId === null
                ? () => {
                    setReplacing(null);
                    setMode("connect");
                    setStep("connect");
                  }
                : null
            }
            onReplaceKey={
              // P11.17: its one key is replaced in place, after a confirm, never a second connection
              !shared && projectId !== null && !oauth
                ? (id: string) => {
                    setReplacing(id);
                    setMode("connect");
                    setStep("connect");
                  }
                : null
            }
          />
        ) : (
          <>
            <StepList current={step === "connected" ? "done" : step} withAssign={withAssign} />
            {step === "connect" ? (
              <ConnectStep
                card={card}
                projectId={projectId}
                replacing={replacing}
                authMode={authMode}
                onAuthModeChange={hasServiceAccount ? setAuthMode : null}
                onSaved={setConnectionId}
                onPassed={(tested) => {
                  setTestedKey(tested);
                  const assign = projectId !== null && shared && (!oauth || tested);
                  setStep(assign ? "assign" : oauth && !tested ? "done" : "connected");
                }}
              />
            ) : step === "connected" ? (
              <ConnectedView card={card} onClose={onClose} />
            ) : step === "assign" && connectionId !== null && projectId !== null ? (
              <div className="space-y-3">
                <div role="status">
                  <KeyWorks connectionId={connectionId} />
                </div>
                <p className="text-sm">
                  Assign what belongs to this project. You can change it later on the Sources tab.
                </p>
                <ConnectionChecks
                  card={card}
                  connectionId={connectionId}
                  projectId={projectId}
                  withTest={false}
                  onAssigned={() => {
                    setAssigned(true);
                  }}
                />
                <DialogFooter className="items-center">
                  {assigned ? null : (
                    <p id="assign-continue-reason" className="text-sm text-muted-foreground">
                      Assign at least one account or app to continue.
                    </p>
                  )}
                  <Button
                    disabled={!assigned}
                    {...(assigned ? {} : { "aria-describedby": "assign-continue-reason" })}
                    onClick={() => {
                      setStep("done");
                    }}
                  >
                    Continue
                  </Button>
                </DialogFooter>
              </div>
            ) : (
              <DoneView
                card={card}
                connectionId={connectionId}
                needsSignIn={oauth && !testedKey}
                assignLater={projectId !== null && shared}
                onClose={onClose}
              />
            )}
          </>
        )}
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
              About {String(card.setup_minutes)} min to set up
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
                    Open {card.display_name}
                    <span className="sr-only"> for step {String(index + 1)}</span>
                    <ExternalLink aria-hidden="true" className="size-3" />
                  </a>
                )}
              </li>
            ))}
          </ol>
        )}
        {card.guides.length === 0 ? null : (
          <ul aria-label="Official guides" className="space-y-1 text-sm">
            {card.guides.map((guide) => (
              <li key={guide.url}>
                <a
                  href={guide.url}
                  target="_blank"
                  rel="noreferrer noopener"
                  className="inline-flex items-center gap-1 underline"
                >
                  {guide.title}
                  <ExternalLink aria-hidden="true" className="size-3" />
                </a>
              </li>
            ))}
          </ul>
        )}
      </CollapsibleContent>
    </Collapsible>
  );
}

/** One credential field: a list for fixed `options`, a text area for a `multiline` key file, else an input. */
export function CredentialInput({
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

/** The fields of a vendor's scheduled export bucket (`export_*`): optional and much longer to set up. */
function isExportField(field: CredentialField): boolean {
  return field.name.startsWith("export_");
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
 * How a save of the typed key ended (P11.17-P11.18 review r2): `refused` is a definite "nothing was saved"
 * (`ok: false` or a 4xx); `unknown` is any other failure, after which the key may be saved.
 */
type SaveOutcome =
  { kind: "saved"; connectionId: string } | { kind: "refused" } | { kind: "unknown" };

/** How a "Test and save" is sent: over another connection's key, or as a new one despite a duplicate. */
type SaveChoice = { target?: string; allowDuplicate?: boolean };

/** The 409 of "Test and save" (P11.49): the key's account is already connected as another connection. */
function duplicateOf(response: Response, refused: unknown): DuplicateConnection | null {
  if (response.status !== 409 || typeof refused !== "object" || refused === null) return null;
  if (!("detail" in refused)) return null;
  const detail = refused.detail;
  if (typeof detail !== "object" || detail === null) return null;
  if (!("connection_id" in detail) || !("display_name" in detail) || !("message" in detail))
    return null;
  const { connection_id, display_name, message } = detail;
  if (typeof connection_id !== "string" || typeof display_name !== "string") return null;
  if (typeof message !== "string") return null;
  return { connection_id, display_name, message };
}

/** Shown when the server did not answer whether it saved the key; the form no longer holds the key. */
/** What the card of a source MIA cannot pull on a schedule yet says (P14.08). */
export const NOT_SYNCING = "Not syncing in this version";

export const UNCONFIRMED_SAVE =
  "MIA could not confirm whether the key was saved, so it was cleared from the form. Check the source's status before you enter it again.";

/**
 * Connect: the form generated from the connector's credential schema, then "Test and save". The typed key
 * is tested first and saved only once the source accepts it (`POST /api/sources/{source}/connect`, P11.17
 * review): a failed key saves nothing, so it may stay in its field with the reason under it, ready to
 * correct, and a retry never makes a second connection. A saved key is dropped from the form at once and
 * never shown again (U-08). So is a key whose save is not certain (P11.17-P11.18 review r2): only a definite
 * refusal (the source refused the key, or the API refused the request with a 4xx) keeps the typed key; a
 * 5xx or no answer at all may follow a saved key, so the form is cleared and says so. While it runs the
 * button says what happens ("Testing the key…", then "Saving…" while the lists behind the dialog refresh),
 * the fields are disabled and a second submit is ignored (P11.17). Replacing a key asks first and names its
 * connection: the one Manage showed ("Replace key"), or the chosen project's own connection of a
 * project-only source; the API refuses a connection of another project (U-09). An OAuth source has nothing
 * to test before its browser sign-in, so it is saved as typed. A key whose account is already connected
 * (P11.49, 409 "Already connected as <name>") saves nothing and keeps the typed key; the form then offers
 * "Replace key" on that connection or "Add anyway" as a second connection.
 */
function ConnectStep({
  card,
  projectId,
  replacing,
  authMode,
  onAuthModeChange,
  onSaved,
  onPassed,
}: {
  card: SourceCard;
  projectId: string | null;
  /** The connection whose key is replaced ("Replace key" in Manage); `null` for a new one. */
  replacing: string | null;
  authMode: "service_account" | "oauth";
  onAuthModeChange: ((mode: "service_account" | "oauth") => void) | null;
  onSaved: (connectionId: string) => void;
  onPassed: (tested: boolean) => void;
}) {
  const client = useApi();
  const refresh = useSourcesRefresh();
  const projects = useProjects(card.connection_level === "project" && projectId === null);
  const [owner, setOwner] = useState("");
  const [name, setName] = useState(card.display_name);
  const [values, setValues] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [failure, setFailure] = useState<CardError | null>(null);
  const [duplicate, setDuplicate] = useState<DuplicateConnection | null>(null);
  const [phase, setPhase] = useState<"idle" | "testing" | "saving">("idle");
  const [confirming, setConfirming] = useState(false);
  // P11.17: state updates land after the click, so a ref is what stops a second submit in between
  const running = useRef(false);
  const busy = phase !== "idle";
  const dualAuth = onAuthModeChange !== null;
  const usingServiceAccount = dualAuth && authMode === "service_account";
  const oauth = card.auth_type === "oauth2_user" && !usingServiceAccount;
  const visibleFields = dualAuth
    ? card.credential_fields.filter((f) =>
        usingServiceAccount
          ? !["client_id", "client_secret", "refresh_token"].includes(f.name)
          : f.name !== "service_account_json",
      )
    : card.credential_fields;
  const modeRequired = (f: CredentialField) =>
    f.required ||
    (usingServiceAccount && f.name === "service_account_json") ||
    (dualAuth && !usingServiceAccount && ["client_id", "client_secret"].includes(f.name));
  const required = visibleFields
    .filter(modeRequired)
    .map((f) => (f.required ? f : { ...f, required: true }));
  const optional = visibleFields.filter((f) => !modeRequired(f) && !isExportField(f));
  // V-18: an export bucket (S3, GCS HMAC, Azure SAS) is its own advanced group, not part of the key guide
  const exportFields = visibleFields.filter((f) => !modeRequired(f) && isExportField(f));
  const submittedValues = dualAuth
    ? Object.fromEntries(
        Object.entries(values).filter(([k]) => visibleFields.some((f) => f.name === k)),
      )
    : values;
  const askOwner = card.connection_level === "project" && projectId === null;
  const ownerId = projectId ?? owner;
  // P11.17: the connection whose key is replaced: the one Manage showed, else the chosen project's own
  // connection of a project-only source (recomputed when the project changes, so never another's, U-09)
  const existing =
    replacing !== null
      ? card.connections.find((c) => c.connection_id === replacing)
      : card.connection_level === "project" && ownerId !== ""
        ? card.connections.find((c) => c.level === "project" && c.owner_project_id === ownerId)
        : undefined;
  const target = existing?.connection_id ?? null;

  /**
   * A request that answered without saving: a 4xx is the API's refusal, made before anything is saved
   * (the key stays, ready to correct); any other answer may follow a saved key (review r2, U-08).
   */
  function notSaved(response: Response, refused: unknown, fallback: string): SaveOutcome {
    if (response.status >= 400 && response.status < 500) {
      setError(errorMessage(refused, fallback));
      return { kind: "refused" };
    }
    return { kind: "unknown" };
  }

  /** An OAuth source: saved as typed, the test follows its browser sign-in. */
  async function save(): Promise<SaveOutcome> {
    if (target !== null) {
      const {
        data,
        error: refused,
        response,
      } = await client.PUT("/api/connections/{connection_id}/credential", {
        params: { path: { connection_id: target } },
        body: { values: submittedValues },
      });
      if (data === undefined) {
        return notSaved(response, refused, "The credential could not be saved.");
      }
      return { kind: "saved", connectionId: target };
    }
    const {
      data,
      error: refused,
      response,
    } = await client.POST("/api/sources/{source}/connections", {
      params: { path: { source: card.source } },
      body: {
        display_name: name.trim(),
        values: submittedValues,
        ...(card.connection_level === "project" ? { project_id: ownerId } : {}),
      },
    });
    if (data === undefined) {
      return notSaved(response, refused, "The connection could not be saved.");
    }
    return { kind: "saved", connectionId: data.connection.connection_id };
  }

  /** "Test and save" of a key source: the API saves the key only if the source accepts it. */
  async function testAndSave(choice: SaveChoice): Promise<SaveOutcome> {
    const replace = choice.target ?? target;
    const {
      data,
      error: refused,
      response,
    } = await client.POST("/api/sources/{source}/connect", {
      params: { path: { source: card.source } },
      body: {
        values: submittedValues,
        ...(replace === null ? { display_name: name.trim() } : { connection_id: replace }),
        ...(card.connection_level === "project" ? { project_id: ownerId } : {}),
        ...(choice.allowDuplicate === true ? { allow_duplicate: true } : {}),
      },
    });
    if (data === undefined) {
      const found = duplicateOf(response, refused);
      if (found !== null) {
        // P11.49: nothing was saved, so the key stays in its field for the owner's choice
        setDuplicate(found);
        return { kind: "refused" };
      }
      return notSaved(response, refused, "The key could not be tested. Nothing was saved.");
    }
    if (!data.ok || data.connection_id === null) {
      // nothing was saved, so the typed key may stay in its field, ready to correct (P11.17, U-08)
      if (data.error === null) setError("The key did not work. Nothing was saved.");
      else setFailure(data.error);
      return { kind: "refused" };
    }
    return { kind: "saved", connectionId: data.connection_id };
  }

  async function run(choice: SaveChoice = {}) {
    running.current = true;
    setPhase(oauth ? "saving" : "testing");
    try {
      let outcome: SaveOutcome;
      try {
        outcome = oauth ? await save() : await testAndSave(choice);
      } catch {
        outcome = { kind: "unknown" }; // no answer at all: the server may still have saved the key
      }
      // U-08: a saved key, and one that may be saved, is dropped at once and never shown again; only a
      // definite refusal keeps it (review r2)
      if (outcome.kind !== "refused") setValues({});
      if (outcome.kind === "unknown") {
        setError(UNCONFIRMED_SAVE);
        void refresh(); // a key that was saved after all shows on its source
        return;
      }
      if (outcome.kind === "refused") return;
      setPhase("saving");
      onSaved(outcome.connectionId);
      await refresh();
      onPassed(!oauth);
    } finally {
      running.current = false;
      setPhase("idle");
    }
  }

  function submit(event: SyntheticEvent) {
    event.preventDefault();
    if (running.current || !card.syncs) return;
    setError(null);
    setFailure(null);
    setDuplicate(null);
    const empty = [
      ...(askOwner && owner === "" ? ["Project"] : []),
      ...required.filter((f) => (values[f.name] ?? "").trim() === "").map((f) => f.title),
      ...(target === null && name.trim() === "" ? ["Connection name"] : []),
    ];
    if (empty.length > 0) {
      setError(`Enter ${empty.join(", ")}.`);
      return;
    }
    if (existing !== undefined) {
      setConfirming(true);
      return;
    }
    void run();
  }

  const label = oauth ? "Save and continue" : "Test and save";
  const busyLabel = phase === "testing" ? "Testing the key…" : "Saving…";
  return (
    <form
      className="space-y-3"
      onSubmit={submit}
      noValidate
      aria-label={`Connect ${card.display_name}`}
      aria-busy={busy}
      data-provider-form={card.source}
    >
      {/* P11.17: one fieldset, so every field and button is off while the key is tested and saved */}
      <fieldset disabled={busy} className="m-0 min-w-0 space-y-3 border-0 p-0">
        {card.syncs ? null : (
          // P14.08: no scheduler entry point yet, so the API refuses the key and the form cannot save it
          <p
            id="not-syncing-reason"
            role="status"
            className="rounded-md border border-border p-3 text-sm"
            data-not-syncing=""
          >
            <strong>{NOT_SYNCING}.</strong> MIA cannot pull {card.display_name} data on a schedule
            yet, so it cannot be connected.
          </p>
        )}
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
        {onAuthModeChange === null ? null : (
          <div className="flex gap-2" role="group" aria-label="Authentication method">
            <Button
              type="button"
              size="sm"
              variant={usingServiceAccount ? "default" : "outline"}
              onClick={() => {
                setError(null);
                setFailure(null);
                onAuthModeChange("service_account");
              }}
            >
              Service account JSON
            </Button>
            <Button
              type="button"
              size="sm"
              variant={!usingServiceAccount ? "default" : "outline"}
              onClick={() => {
                setError(null);
                setFailure(null);
                onAuthModeChange("oauth");
              }}
            >
              OAuth client
            </Button>
          </div>
        )}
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
            {target === null ? (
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
            {exportFields.length === 0 ? null : (
              <fieldset className="space-y-3 rounded-md border border-border p-3">
                <legend className="px-1 text-sm font-medium">Advanced: export bucket</legend>
                <CredentialFields fields={exportFields} values={values} onChange={setValues} />
              </fieldset>
            )}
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
            <p className="text-sm">Nothing was saved; correct the key and test again.</p>
          </>
        )}
        {duplicate === null ? null : (
          <div
            role="alert"
            className="space-y-2 rounded-md border border-border p-3 text-sm"
            data-duplicate={duplicate.connection_id}
          >
            <p className="font-medium">{duplicate.message}</p>
            <p>
              This key reaches the same account as {duplicate.display_name}. Nothing was saved yet.
            </p>
            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                size="sm"
                onClick={() => {
                  if (running.current) return;
                  const choice = { target: duplicate.connection_id };
                  setDuplicate(null);
                  void run(choice);
                }}
              >
                Replace key
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => {
                  if (running.current) return;
                  setDuplicate(null);
                  void run({ allowDuplicate: true });
                }}
              >
                Add anyway
              </Button>
            </div>
          </div>
        )}
        <DialogFooter>
          <Button
            type="submit"
            data-phase={phase}
            disabled={!card.syncs}
            {...(card.syncs ? {} : { "aria-describedby": "not-syncing-reason" })}
          >
            {busy ? <LoaderCircle aria-hidden="true" className="animate-spin" /> : null}
            {busy ? busyLabel : label}
          </Button>
        </DialogFooter>
      </fieldset>
      <AlertDialog open={confirming} onOpenChange={setConfirming}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Replace the {card.display_name} key?</AlertDialogTitle>
            <AlertDialogDescription>
              {existing?.display_name ?? card.display_name} already has a key for this project.
              Saving replaces it; the project keeps one {card.display_name} connection.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                void run();
              }}
            >
              Replace key
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </form>
  );
}

/**
 * The passed "Test and save" of a key source without Assign (P11.17): the source's mark and
 * "Connected · key works" in place of the form, then the dialog closes by itself; the list behind it
 * already shows the source with its readiness.
 */
function ConnectedView({ card, onClose }: { card: SourceCard; onClose: () => void }) {
  // the parents pass a new closure on every render; the timer starts once and calls the latest one
  const close = useRef(onClose);
  useEffect(() => {
    close.current = onClose;
  });
  useEffect(() => {
    const timer = window.setTimeout(() => {
      close.current();
    }, CONNECTED_CLOSE_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, []);
  return (
    <div
      role="status"
      className="flex items-center gap-3 rounded-md border border-border p-4"
      data-connected=""
    >
      {isProviderId(card.source) ? <ProviderMark provider={card.source} /> : null}
      <p className="flex items-center gap-2 font-medium">
        <CircleCheck aria-hidden="true" className="size-4 shrink-0 text-success" />
        Connected · key works
      </p>
    </div>
  );
}

function DoneView({
  card,
  connectionId,
  needsSignIn,
  assignLater,
  onClose,
}: {
  card: SourceCard;
  connectionId: string | null;
  /** True when the saved credential still needs browser OAuth sign-in. */
  needsSignIn: boolean;
  /** A shared OAuth source of a project: what belongs to it is assigned after the sign-in. */
  assignLater: boolean;
  onClose: () => void;
}) {
  const oauth = needsSignIn;
  const detail = useConnection(connectionId ?? "", connectionId !== null && !oauth);
  const connection = detail.data?.connection;
  return (
    <div className="space-y-3" role="status">
      {oauth || connectionId === null ? null : <KeyWorks connectionId={connectionId} />}
      <p className="font-medium">
        {oauth
          ? `${card.display_name} is saved. Sign in to finish.${
              assignLater ? " Then assign what belongs to this project." : ""
            }`
          : `${card.display_name} is connected. ${firstSyncText(connection?.sync)}`}
      </p>
      {oauth && connectionId !== null ? (
        <SignInSection connectionId={connectionId} source={card.source} />
      ) : null}
      <DialogFooter>
        {connection === undefined || oauth ? null : <SyncNowButton connection={connection} />}
        {connectionId === null ? null : (
          <Button variant="outline" asChild>
            <Link to="/connections/$connectionId" params={{ connectionId }}>
              Open connection
            </Link>
          </Button>
        )}
        <Button onClick={onClose}>Done</Button>
      </DialogFooter>
    </div>
  );
}

/** The inline result of a passed "Test and save" at the top of the next step (P13.22, V-33). */
function KeyWorks({ connectionId }: { connectionId: string }) {
  const detail = useConnection(connectionId);
  return (
    <p className="flex items-center gap-2 text-sm font-medium" data-key-works="">
      <CircleCheck aria-hidden="true" className="size-4 shrink-0 text-success" />
      {keyWorksText(detail.data?.streams ?? [])}
    </p>
  );
}

/** Manage: the saved connections of a connected source, their test and what belongs to the project. */
function ManageView({
  card,
  projectId,
  initialConnectionId,
  onConnectAnother,
  onReplaceKey,
  onDone,
}: {
  card: SourceCard;
  projectId: string | null;
  initialConnectionId: string | undefined;
  onConnectAnother: (() => void) | null;
  /**
   * A project-only source of a project: the shown connection's key is replaced, never joined by a second
   * (P11.17).
   */
  onReplaceKey: ((connectionId: string) => void) | null;
  onDone: () => void;
}) {
  const connections = card.connections;
  const [connectionId, setConnectionId] = useState(
    connections.find((c) => c.connection_id === initialConnectionId)?.connection_id ??
      connectedOf(card)[0]?.connection_id ??
      connections[0]?.connection_id ??
      "",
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
          <dd>
            <span data-key-state="">
              <StatusBadge health={keyState(current)} />
            </span>
          </dd>
          {current.needs_sign_in ? (
            // P13.31: before the sign-in, "Never expires" said nothing useful
            <>
              <dt className="text-muted-foreground">Sign-in</dt>
              <dd>Needed</dd>
            </>
          ) : (
            <>
              <dt className="text-muted-foreground">Key</dt>
              <dd>{current.credential_set ? expiryText(current.expires_at) : "Not saved"}</dd>
            </>
          )}
        </dl>
      )}
      {current === undefined || !current.credential_set ? null : (
        <ManageSyncEvery
          key={`sync-every-${current.connection_id}`}
          connectionId={current.connection_id}
        />
      )}
      {current === undefined ? null : projectId === null ? (
        <ConnectionTest
          connectionId={current.connection_id}
          blocked={current.needs_sign_in ? testBlockedText(card.source) : null}
        />
      ) : (
        <ConnectionChecks
          key={current.connection_id}
          card={card}
          connectionId={current.connection_id}
          projectId={projectId}
          withTest
          testBlocked={current.needs_sign_in ? testBlockedText(card.source) : null}
        />
      )}
      {current === undefined || projectId === null || card.connection_level !== "account" ? null : (
        <AssignById
          key={`by-id-${current.connection_id}`}
          connectionId={current.connection_id}
          projectId={projectId}
        />
      )}
      <DialogFooter>
        {onConnectAnother === null ? null : (
          <Button variant="outline" onClick={onConnectAnother}>
            Connect another
          </Button>
        )}
        {onReplaceKey === null || current === undefined ? null : (
          <Button
            variant="outline"
            onClick={() => {
              onReplaceKey(current.connection_id);
            }}
          >
            Replace key
          </Button>
        )}
        {current === undefined ? null : (
          <Button variant="outline" asChild>
            <Link to="/connections/$connectionId" params={{ connectionId: current.connection_id }}>
              Open connection
            </Link>
          </Button>
        )}
        <Button onClick={onDone}>Done</Button>
      </DialogFooter>
    </div>
  );
}

/**
 * "Sync every" in Manage (P11.57): read from the connection itself (the card lists no schedule); hidden
 * until it loads or when it cannot be read, so Manage never waits on it.
 */
function ManageSyncEvery({ connectionId }: { connectionId: string }) {
  const { data } = useConnection(connectionId);
  const update = useConnectionUpdate();
  if (data === undefined) return null;
  return (
    <SyncEveryControl
      connectionId={connectionId}
      value={data.connection.sync_every}
      onSaved={update}
    />
  );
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
    void refresh();
  }
  return { test, error, busy, run };
}

/**
 * "Test connection", off with its reason while `blocked` says why (P13.31: an OAuth source before its
 * sign-in has nothing to test yet).
 */
function TestButton({
  busy,
  blocked,
  onRun,
}: {
  busy: boolean;
  blocked: string | null;
  onRun: () => void;
}) {
  const reasonId = useId();
  return (
    <>
      <Button
        variant="outline"
        disabled={busy || blocked !== null}
        onClick={onRun}
        {...(blocked === null ? {} : { "aria-describedby": reasonId })}
      >
        Test connection
      </Button>
      {blocked === null ? null : (
        <p id={reasonId} className="basis-full text-sm text-muted-foreground" data-test-blocked="">
          {blocked}
        </p>
      )}
    </>
  );
}

function ConnectionTest({
  connectionId,
  blocked,
}: {
  connectionId: string;
  blocked: string | null;
}) {
  const { test, error, busy, run } = useConnectionTest(connectionId);
  return (
    <div className="space-y-2">
      <TestButton busy={busy} blocked={blocked} onRun={() => void run()} />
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
  testBlocked = null,
  onAssigned,
}: {
  card: SourceCard;
  connectionId: string;
  projectId: string;
  withTest: boolean;
  /** Why Test is off (before an OAuth sign-in, P13.31); `null` when it can run. */
  testBlocked?: string | null;
  /** Called once a part of this connection belongs to the project (found so, or just assigned). */
  onAssigned?: () => void;
}) {
  const client = useApi();
  const updateProject = useProjectUpdate();
  const tester = useConnectionTest(connectionId);
  const captionId = useId();
  const projects = useProjects();
  const projectName =
    projects.data?.find((p) => p.project_id === projectId)?.name ?? "this project";
  const [parts, setParts] = useState<DiscoveredPartInfo[] | null>(null);
  const [discoveryError, setDiscoveryError] = useState<CardError | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // P11.28: a new discovery run goes back to page 1; an assignment keeps the search and the page
  const [runs, setRuns] = useState(0);
  const pages = useSearchPages(parts ?? [], (part) => partSearchTexts(card.source, part), runs);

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
    setRuns((n) => n + 1);
    setDiscoveryError(data.error);
    if (data.ok && data.parts.some((p) => p.project_id === projectId)) onAssigned?.();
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
    onAssigned?.();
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
          <TestButton
            busy={busy || tester.busy}
            blocked={testBlocked}
            onRun={() => void tester.run()}
          />
        ) : null}
        <Button
          variant="outline"
          disabled={busy}
          title="Look up what this account can see so you can add it to a project."
          onClick={() => void discover()}
        >
          Find apps and campaigns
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
        <div className="space-y-2">
          <ListSearch query={pages.query} onChange={pages.setQuery} />
          {pages.total === 0 ? (
            <NoMatches query={pages.query} />
          ) : (
            <Table className="w-full table-fixed text-left text-sm" aria-describedby={captionId}>
              <TableCaption id={captionId} className="sr-only">
                What the {card.display_name} credential sees
              </TableCaption>
              <TableHeader>
                <TableRow className="border-b border-border">
                  <TableHead scope="col" className="py-2 whitespace-normal">
                    Name
                  </TableHead>
                  <TableHead scope="col" className="w-48 py-2 pl-4 whitespace-normal">
                    Project
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {pages.items.map((part) => {
                  const name = part.name ?? part.label;
                  return (
                    <TableRow
                      key={`${part.selector_type}/${part.selector_value}`}
                      className="border-b border-border align-middle"
                    >
                      <TableCell className="py-2 pr-2 whitespace-normal">
                        <span className="block break-words">{name}</span>
                        <span className="block text-xs text-muted-foreground" data-part-detail="">
                          {partDetail(card.source, part)}
                        </span>
                      </TableCell>
                      <TableCell className="py-2 pl-4 whitespace-normal">
                        {part.project_id === projectId ? (
                          "This project"
                        ) : part.project_id !== null ? (
                          (part.project_name ?? part.project_id)
                        ) : (
                          <Button
                            size="sm"
                            variant="outline"
                            aria-label={`Add to ${projectName}: ${name}`}
                            onClick={() => void mark(part)}
                          >
                            Add to {projectName}
                          </Button>
                        )}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
          <ListPager pages={pages} label={`Pages of what ${card.display_name} shows`} />
        </div>
      )}
    </div>
  );
}

/** What the search of a found part matches: its name, label, ID (raw and as shown) and detail (P11.28). */
function partSearchTexts(source: string, part: DiscoveredPartInfo): (string | null | undefined)[] {
  return [part.name, part.label, part.selector_value, part.detail, partDetail(source, part)];
}

/**
 * The muted line under a found part's name (R-10): the account ID in the network's format and what the
 * source reports with it ("123-456-7890 · USD"), else what kind of part it is and its ID.
 */
function partDetail(source: string, part: DiscoveredPartInfo): string {
  const id =
    part.selector_type === "ad_account"
      ? formatAccountId(source, part.selector_value)
      : part.selector_value;
  if (part.detail !== null && part.detail !== undefined) return `${id} · ${part.detail}`;
  const kind =
    part.selector_type in SELECTOR_LABELS
      ? SELECTOR_LABELS[part.selector_type as keyof typeof SELECTOR_LABELS]
      : null;
  return kind === null ? id : `${kind} · ${id}`;
}

type SelectorType = BindingCreate["selector_type"];
const SELECTOR_TYPES = Object.keys(SELECTOR_LABELS) as SelectorType[];

/**
 * "Advanced: assign by ID" (P13.20, V-05): for a part discovery cannot list, the part and its ID as the
 * source writes it. It lives in the shared source's Manage dialog, not on the Sources tab.
 */
function AssignById({ connectionId, projectId }: { connectionId: string; projectId: string }) {
  const client = useApi();
  const update = useProjectUpdate();
  const refresh = useSourcesRefresh();
  const [selector, setSelector] = useState<SelectorType>("ad_account");
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  async function assign(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    setDone(null);
    if (value.trim() === "") {
      setError("Enter the ID the source uses.");
      return;
    }
    const { data, error: failure } = await client.POST("/api/projects/{project_id}/bindings", {
      params: { path: { project_id: projectId } },
      body: { connection_id: connectionId, selector_type: selector, selector_value: value.trim() },
    });
    if (data === undefined) {
      setError(
        errorMessage(failure, "Couldn't assign it to this project. Check the ID and try again."),
      );
      return;
    }
    setDone(`${SELECTOR_LABELS[selector]} ${value.trim()} is assigned to this project.`);
    setValue("");
    update(data);
    void refresh();
  }

  return (
    <Collapsible>
      <CollapsibleTrigger asChild>
        <Button type="button" variant="ghost" size="sm" className="px-0">
          <ChevronDown
            aria-hidden="true"
            className="transition-transform [[data-state=closed]>&]:-rotate-90"
          />
          Advanced: assign by ID
        </Button>
      </CollapsibleTrigger>
      <CollapsibleContent className="pt-2">
        <form
          className="space-y-3 rounded-md border border-border p-3"
          onSubmit={(event) => void assign(event)}
          noValidate
          aria-label="Assign by ID"
        >
          <Field label="What it is">
            {(id) => (
              <select
                id={id}
                className={SELECT_CLASS}
                value={selector}
                onChange={(event) => {
                  setSelector(event.target.value as SelectorType);
                }}
              >
                {SELECTOR_TYPES.map((type) => (
                  <option key={type} value={type}>
                    {SELECTOR_LABELS[type]}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Field label="ID" hint="The ID the source uses, for example act_1234 for an ad account.">
            {(id, hintId) => (
              <Input
                id={id}
                aria-describedby={hintId}
                autoComplete="off"
                spellCheck={false}
                value={value}
                onChange={(event) => {
                  setValue(event.target.value);
                }}
              />
            )}
          </Field>
          {error === null ? null : <ErrorText>{error}</ErrorText>}
          {done === null ? null : (
            <p role="status" className="text-sm">
              {done}
            </p>
          )}
          <Button type="submit" variant="outline">
            Assign to this project
          </Button>
        </form>
      </CollapsibleContent>
    </Collapsible>
  );
}
