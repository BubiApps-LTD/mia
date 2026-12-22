// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { TriangleAlert } from "lucide-react";
import { type ReactNode, type SyntheticEvent, useState } from "react";

import { setCsrfToken, type SettingsState, type TotpEnrollmentInfo } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import {
  AUTH_QUERY_KEY,
  SESSIONS_QUERY_KEY,
  READ_DENY_QUERY_KEY,
  SETTINGS_QUERY_KEY,
  useLogs,
  useRepoReadDeny,
  useSessions,
  useSettings,
} from "@/api/queries";
import { QueryFallback, QueryState } from "@/components/states";
import { ErrorText, Field } from "@/components/form";
import { SwitchField } from "@/components/switch-field";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { CopyCommand } from "@/components/copy-command";
import {
  COMPOSE_PROJECT,
  copyKeyCommand,
  isContainerKeyPath,
  isKeyVolumePath,
  KEY_LOSS_LINE,
} from "@/lib/key-loss";
import { PasswordInput } from "@/components/password-input";
import { describeUserAgent } from "@/lib/user-agent";
import { SETTINGS_PAGES } from "@/shell/nav";
import { LocalTime } from "@/components/local-time";

type LogLevel = "DEBUG" | "INFO" | "WARNING" | "ERROR" | "CRITICAL";
const LOG_LEVELS: LogLevel[] = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"];

function formatBytes(size: number): string {
  if (size < 1024) return `${String(size)} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  if (size < 1024 * 1024 * 1024) return `${(size / (1024 * 1024)).toFixed(1)} MB`;
  return `${(size / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section
      aria-label={title}
      className="space-y-3 rounded-lg border border-border bg-card p-4 [&_form]:max-w-[30rem]"
    >
      <h2 className="text-lg font-semibold">{title}</h2>
      {children}
    </section>
  );
}

/** A saved/failed line under a form; the status is announced politely, the error as an alert. */
function Outcome({ saved, error }: { saved: string | null; error: string | null }) {
  if (error !== null) return <ErrorText>{error}</ErrorText>;
  if (saved !== null) return <p role="status">{saved}</p>;
  return null;
}

/** Keeps the cached settings in step after a change. */
function useSettingsUpdate() {
  const queryClient = useQueryClient();
  return (patch: Partial<SettingsState>) => {
    queryClient.setQueryData<SettingsState>(SETTINGS_QUERY_KEY, (current) =>
      current === undefined ? current : { ...current, ...patch },
    );
  };
}

/**
 * The Settings frame (P13.12): the title and the sub-page links, each one a URL (`/settings/<page>`);
 * the chosen sub-page renders below.
 */
export function SettingsLayout({ children }: { children: ReactNode }) {
  return (
    <section className="space-y-6">
      <h1 className="text-2xl font-semibold">Settings</h1>
      <nav aria-label="Settings sections" className="border-b-2 border-border">
        <ul className="-mb-0.5 flex flex-wrap gap-1">
          {SETTINGS_PAGES.map(({ page, label }) => (
            <li key={page}>
              <Link
                to={`/settings/${page}`}
                activeOptions={{ exact: true, includeHash: false, includeSearch: false }}
                className="inline-flex h-9 items-center border-b-2 border-transparent px-3 text-sm font-medium text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none aria-[current=page]:border-primary aria-[current=page]:text-foreground"
              >
                {label}
              </Link>
            </li>
          ))}
        </ul>
      </nav>
      {children}
    </section>
  );
}

/** Renders its children once the settings are loaded, or the error. */
function WithSettings({ children }: { children: (state: SettingsState) => ReactNode }) {
  const settings = useSettings();
  return (
    <QueryState query={settings} label="the settings" shape="detail">
      {(state) => <div className="space-y-6">{children(state)}</div>}
    </QueryState>
  );
}

/** General: the public URL (remote access) and the update check. */
export function SettingsGeneralPage() {
  return (
    <WithSettings>
      {(state) => (
        <>
          <PublicUrlSection state={state} />
          <UpdateCheckSection state={state} />
        </>
      )}
    </WithSettings>
  );
}

/** Security: password, two-factor sign-in, sessions and the master key (its path, never the key). */
export function SettingsSecurityPage() {
  return (
    <WithSettings>
      {(state) => (
        <>
          <Section title="Password">
            <PasswordForm />
          </Section>
          <Section title="Two-factor sign-in">
            <TotpSettings enabled={state.security.totp_enabled} />
          </Section>
          <Section title="Sessions">
            <SessionsList />
          </Section>
          <MasterKeySection state={state} />
        </>
      )}
    </WithSettings>
  );
}

/** Backups: the local backups and how many to keep, and the data retention. */
export function SettingsBackupsPage() {
  return (
    <WithSettings>
      {(state) => (
        <>
          <BackupsSection state={state} />
          <RetentionSection state={state} />
        </>
      )}
    </WithSettings>
  );
}

/** Repos: the files agents never read in connected repositories. */
export function SettingsReposPage() {
  return (
    <div className="space-y-6">
      <RepoReadDenySection />
    </div>
  );
}

/** Logs: the newest records of the running service. */
export function SettingsLogsPage() {
  return (
    <div className="space-y-6">
      <LogsSection />
    </div>
  );
}

/** About: version, license, data folder and the published generation. */
export function SettingsAboutPage() {
  return <WithSettings>{(state) => <AboutSection state={state} />}</WithSettings>;
}

// --- public URL ----------------------------------------------------------------------------------------

function PublicUrlSection({ state }: { state: SettingsState }) {
  const client = useApi();
  const update = useSettingsUpdate();
  const [value, setValue] = useState(state.public_url.public_url ?? "");
  const [saved, setSaved] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function save(next: string | null) {
    setSaved(null);
    setError(null);
    const { data, error: failure } = await client.PUT("/api/settings/public-url", {
      body: { public_url: next },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The public URL was not saved."));
      return;
    }
    update({ public_url: data });
    setValue(data.public_url ?? "");
    setSaved(data.public_url === null ? "Public URL cleared." : "Public URL saved.");
  }

  return (
    <Section title="Public URL">
      <p className="text-sm">
        The HTTPS address agents on other computers use to reach MIA, usually through a reverse
        proxy or a tunnel that holds the certificate. Leave it empty if your agents run on this
        server.
      </p>
      <form
        className="space-y-3"
        onSubmit={(event) => {
          event.preventDefault();
          void save(value.trim() === "" ? null : value.trim());
        }}
      >
        <Field label="Public URL" hint="For example https://mia.example.com (no path).">
          {(id, hintId) => (
            <Input
              id={id}
              type="url"
              inputMode="url"
              placeholder="https://"
              aria-describedby={hintId}
              value={value}
              onChange={(event) => {
                setValue(event.target.value);
              }}
            />
          )}
        </Field>
        <div className="flex gap-2">
          <Button type="submit">Save public URL</Button>
          {state.public_url.public_url === null ? null : (
            <Button type="button" variant="outline" onClick={() => void save(null)}>
              Clear
            </Button>
          )}
        </div>
      </form>
      <p className="text-sm">
        MCP endpoint: <code className="break-all">{state.public_url.mcp_endpoint}</code>
      </p>
      <p className="text-sm">
        On this server: <code className="break-all">{state.public_url.local_url}</code>
      </p>
      <p className="text-sm text-muted-foreground">
        Set by MIA_LOCAL_URL when the container starts. To move MIA to another port, change MIA_PORT
        in the compose file, or the -p port and MIA_LOCAL_URL together.
      </p>
      <Outcome saved={saved} error={error} />
    </Section>
  );
}

// --- backups -------------------------------------------------------------------------------------------

function BackupsSection({ state }: { state: SettingsState }) {
  const client = useApi();
  const update = useSettingsUpdate();
  const backups = state.backups;
  const [keep, setKeep] = useState(String(backups.keep));
  const [saved, setSaved] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function save(event: SyntheticEvent) {
    event.preventDefault();
    setSaved(null);
    setError(null);
    const { data, error: failure } = await client.PUT("/api/settings/backups", {
      body: { keep: Number(keep) },
    });
    if (data === undefined) setError(errorMessage(failure, "The backup setting was not saved."));
    else {
      update({ backups: data });
      setSaved("Backup setting saved.");
    }
  }

  return (
    <Section title="Backups">
      <Alert variant="warning" role="note">
        <TriangleAlert aria-hidden="true" />
        <AlertTitle>Backups don&apos;t include your encryption key.</AlertTitle>
        <AlertDescription>
          <p data-key-loss="">{KEY_LOSS_LINE}</p>
          <p>Keep a copy of the key file somewhere other than this server.</p>
          <Link to="/settings/security" className="font-medium text-foreground underline">
            Where&apos;s my encryption key?
          </Link>
        </AlertDescription>
      </Alert>
      <p className="text-sm">
        Daily local backups are kept in{" "}
        <code className="font-mono break-all">{backups.directory}</code>. They sit on the same disk;
        copy them elsewhere for full recovery.
      </p>
      <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => void save(event)}>
        <Field label="Local backups to keep">
          {(id) => (
            <Input
              id={id}
              type="number"
              min={1}
              max={backups.max_keep}
              className="w-28"
              value={keep}
              onChange={(event) => {
                setKeep(event.target.value);
              }}
            />
          )}
        </Field>
        <Button type="submit">Save</Button>
      </form>
      <Outcome saved={saved} error={error} />
      {backups.files.length === 0 ? (
        <p className="text-sm text-muted-foreground">No local backup yet.</p>
      ) : (
        <ul aria-label="Local backups" className="space-y-1 text-sm">
          {backups.files.map((file) => (
            <li key={file.name}>
              <LocalTime value={file.modified_at} /> · {formatBytes(file.size_bytes)} ·{" "}
              <span className="font-mono text-muted-foreground">{file.name}</span>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}

// --- retention -----------------------------------------------------------------------------------------

function RetentionSection({ state }: { state: SettingsState }) {
  const client = useApi();
  const update = useSettingsUpdate();
  const retention = state.retention;
  const [months, setMonths] = useState(String(retention.deep_mode_months));
  const [compaction, setCompaction] = useState(retention.compaction);
  const [saved, setSaved] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function save(event: SyntheticEvent) {
    event.preventDefault();
    setSaved(null);
    setError(null);
    const { data, error: failure } = await client.PUT("/api/settings/retention", {
      body: { deep_mode_months: Number(months), compaction },
    });
    if (data === undefined) setError(errorMessage(failure, "The retention was not saved."));
    else {
      update({ retention: data });
      setSaved("Retention saved.");
    }
  }

  return (
    <Section title="Data retention">
      <form className="space-y-3" onSubmit={(event) => void save(event)}>
        <Field
          label="Firebase raw events: months to keep"
          hint="Older events are deleted a whole month at a time. Every deletion is logged."
        >
          {(id, hintId) => (
            <Input
              id={id}
              type="number"
              min={1}
              max={retention.max_deep_mode_months}
              className="w-28"
              aria-describedby={hintId}
              value={months}
              onChange={(event) => {
                setMonths(event.target.value);
              }}
            />
          )}
        </Field>
        <SwitchField
          label="Compact older months to save disk space (recommended)"
          hint="Merges the stored files of each closed month into one file."
          checked={compaction}
          onCheckedChange={setCompaction}
        />
        <Button type="submit">Save retention</Button>
      </form>
      <Outcome saved={saved} error={error} />
    </Section>
  );
}

// --- security ------------------------------------------------------------------------------------------

const ROTATION_TEXT: Record<SettingsState["security"]["master_key"]["rotation"], string | null> = {
  ready: null,
  rotating:
    "A rotation started and has not finished. Run the command again to finish it; credentials cannot be saved until then.",
  restart_required:
    "The key was rotated. Restart MIA so it loads the new key; credentials cannot be saved until then.",
  environment:
    "The key comes from MIA_MASTER_KEY and cannot be rotated in place. Put it in a key file first.",
};

function MasterKeySection({ state }: { state: SettingsState }) {
  const key = state.security.master_key;
  const fromFile = key.source !== "environment" && key.path !== null;
  return (
    <Section title="Encryption key">
      <p className="text-sm">
        This encryption key protects your saved source credentials. MIA never shows it here; keep a
        copy of the key file away from this server.
      </p>
      <p className="text-sm" data-key-loss="">
        {KEY_LOSS_LINE}
      </p>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="text-muted-foreground">Key ID</dt>
        <dd className="font-mono">{key.key_id}</dd>
        <dt className="text-muted-foreground">Kept in</dt>
        <dd>
          {fromFile ? "A key file on this server" : "The MIA_MASTER_KEY environment variable"}
        </dd>
        {fromFile ? (
          <>
            <dt className="text-muted-foreground">Key file path</dt>
            <dd className="font-mono break-all">{key.path}</dd>
          </>
        ) : null}
      </dl>
      {fromFile && key.path !== null ? (
        <div className="space-y-1 text-sm">
          <h3 className="font-semibold">Copy key file off the server</h3>
          {isContainerKeyPath(key.path) ? (
            <p data-copy-key-line="">
              This path is inside the MIA container.{" "}
              {isKeyVolumePath(key.path) ? (
                <>
                  On the server the file lives in the Docker volume{" "}
                  <code className="font-mono">mia-keys</code>, so read it through the container.
                </>
              ) : (
                <>
                  On the server the file sits next to{" "}
                  <code className="font-mono">compose.yaml</code> (or where{" "}
                  <code className="font-mono">MIA_MASTER_KEY_FILE</code> points).
                </>
              )}{" "}
              Run this on your computer to copy it (
              <code className="font-mono">-p {COMPOSE_PROJECT}</code> is the project name in{" "}
              <code className="font-mono">compose.yaml</code>; use yours if you started MIA with
              another <code className="font-mono">-p</code>):
            </p>
          ) : (
            <p data-copy-key-line="">Run this on your computer to copy the key file:</p>
          )}
          <CopyCommand label="the copy command" command={copyKeyCommand(key.path)} />
          <p className="text-muted-foreground">
            Store it in a password manager or on a drive you keep safe.
          </p>
        </div>
      ) : null}
      <h3 className="font-semibold">Rotate encryption key</h3>
      <p className="text-sm">Use this if you think the key file leaked.</p>
      {ROTATION_TEXT[key.rotation] === null ? null : (
        <p className="text-sm" role="status">
          {ROTATION_TEXT[key.rotation]}
        </p>
      )}
      {key.rotate_command === null ? null : (
        <>
          <p className="text-sm">
            It protects all saved credentials with a new key. Run this command on your server, back
            up the new key, then restart MIA:
          </p>
          <CopyCommand label="the rotate command" command={key.rotate_command} />
        </>
      )}
    </Section>
  );
}

/**
 * Change password (P13.28, R-20): every field has the sign-in page's show/hide switch, and the new
 * password is typed twice, so a typo can't lock out the one admin. A mismatch is caught here and
 * nothing is sent.
 */
function PasswordForm() {
  const client = useApi();
  const queryClient = useQueryClient();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const [saved, setSaved] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function save(event: SyntheticEvent) {
    event.preventDefault();
    setSaved(null);
    setError(null);
    if (next !== repeat) {
      setError("The new passwords don't match. Type the same password in both fields.");
      return;
    }
    const { data, error: failure } = await client.POST("/api/auth/password", {
      body: { current_password: current, new_password: next },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The password was not changed."));
      return;
    }
    setCsrfToken(data.csrf_token);
    queryClient.setQueryData(AUTH_QUERY_KEY, data);
    void queryClient.invalidateQueries({ queryKey: SESSIONS_QUERY_KEY });
    setCurrent("");
    setNext("");
    setRepeat("");
    setSaved("Password changed. Every other session was signed out.");
  }

  return (
    <form className="space-y-3" onSubmit={(event) => void save(event)}>
      <Field label="Current password">
        {(id) => (
          <PasswordInput
            id={id}
            autoComplete="current-password"
            value={current}
            onChange={(event) => {
              setCurrent(event.target.value);
            }}
          />
        )}
      </Field>
      <Field label="New password" hint="8 to 1,024 characters.">
        {(id, hintId) => (
          <PasswordInput
            id={id}
            autoComplete="new-password"
            aria-describedby={hintId}
            value={next}
            onChange={(event) => {
              setNext(event.target.value);
            }}
          />
        )}
      </Field>
      <Field label="Confirm new password">
        {(id) => (
          <PasswordInput
            id={id}
            autoComplete="new-password"
            aria-invalid={repeat !== "" && repeat !== next ? true : undefined}
            value={repeat}
            onChange={(event) => {
              setRepeat(event.target.value);
            }}
          />
        )}
      </Field>
      <Button type="submit">Change password</Button>
      <Outcome saved={saved} error={error} />
    </form>
  );
}

function TotpSettings({ enabled }: { enabled: boolean }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [enrollment, setEnrollment] = useState<TotpEnrollmentInfo | null>(null);
  // V-41: the password is asked only after the owner chose to set up two-factor sign-in
  const [starting, setStarting] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  function refresh() {
    void queryClient.invalidateQueries({ queryKey: SETTINGS_QUERY_KEY, exact: true });
    void queryClient.invalidateQueries({ queryKey: AUTH_QUERY_KEY });
  }

  async function begin(event: SyntheticEvent) {
    event.preventDefault();
    setSaved(null);
    setError(null);
    const { data, error: failure } = await client.POST("/api/auth/totp/setup", {
      body: { password },
    });
    if (data === undefined) setError(errorMessage(failure, "Two-factor sign-in could not start."));
    else {
      setEnrollment(data);
      setPassword("");
    }
  }

  async function confirm(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    const { response, error: failure } = await client.POST("/api/auth/totp/enable", {
      body: { code: code.trim() },
    });
    if (!response.ok) {
      setError(errorMessage(failure, "That code was not accepted."));
      return;
    }
    setEnrollment(null);
    setStarting(false);
    setCode("");
    setSaved("Two-factor sign-in is on.");
    refresh();
  }

  async function disable(event: SyntheticEvent) {
    event.preventDefault();
    setSaved(null);
    setError(null);
    const { response, error: failure } = await client.POST("/api/auth/totp/disable", {
      body: { password, code: code.trim() },
    });
    if (!response.ok) {
      setError(errorMessage(failure, "Two-factor sign-in was not turned off."));
      return;
    }
    setPassword("");
    setCode("");
    setSaved("Two-factor sign-in is off.");
    refresh();
  }

  const passwordField = (
    <Field label="Password">
      {(id) => (
        <Input
          id={id}
          type="password"
          autoComplete="current-password"
          value={password}
          onChange={(event) => {
            setPassword(event.target.value);
          }}
        />
      )}
    </Field>
  );
  const codeField = (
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
  );

  return (
    <div className="space-y-3">
      {enabled ? (
        <form className="space-y-3" onSubmit={(event) => void disable(event)}>
          <p className="text-sm">On: sign-ins ask for a code from your authenticator app.</p>
          {passwordField}
          {codeField}
          <Button type="submit" variant="outline">
            Turn off two-factor sign-in
          </Button>
        </form>
      ) : enrollment === null && !starting ? (
        <div className="space-y-3">
          <p className="text-sm">Off. Ask for a code from an authenticator app at every sign-in.</p>
          <Button
            type="button"
            variant="outline"
            onClick={() => {
              setStarting(true);
            }}
          >
            Set up two-factor sign-in
          </Button>
        </div>
      ) : enrollment === null ? (
        <form className="space-y-3" onSubmit={(event) => void begin(event)}>
          <p className="text-sm">Enter your password to start.</p>
          {passwordField}
          <div className="flex gap-2">
            <Button type="submit">Continue</Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                setStarting(false);
                setPassword("");
              }}
            >
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <form className="space-y-3" onSubmit={(event) => void confirm(event)}>
          <p className="text-sm">
            Add this secret to your authenticator app. Copy it now; you cannot view it again.{" "}
            <code className="rounded bg-muted px-1 break-all">{enrollment.secret}</code>
          </p>
          <p className="text-sm break-all text-muted-foreground">{enrollment.otpauth_uri}</p>
          {codeField}
          <Button type="submit" variant="outline">
            Turn on two-factor sign-in
          </Button>
        </form>
      )}
      <Outcome saved={saved} error={error} />
    </div>
  );
}

function SessionsList() {
  const client = useApi();
  const queryClient = useQueryClient();
  const sessions = useSessions();
  const [error, setError] = useState<string | null>(null);

  async function revoke(sessionId: string): Promise<boolean> {
    const { response, error: failure } = await client.DELETE("/api/auth/sessions/{session_id}", {
      params: { path: { session_id: sessionId } },
    });
    if (!response.ok) setError(errorMessage(failure, "The session was not signed out."));
    return response.ok;
  }

  async function revokeOne(sessionId: string) {
    setError(null);
    await revoke(sessionId);
    void queryClient.invalidateQueries({ queryKey: SESSIONS_QUERY_KEY });
  }

  async function revokeOthers(ids: string[]) {
    setError(null);
    for (const id of ids) {
      if (!(await revoke(id))) break;
    }
    void queryClient.invalidateQueries({ queryKey: SESSIONS_QUERY_KEY });
  }

  const others = (sessions.data ?? []).filter((s) => !s.current).map((s) => s.session_id);
  return (
    <div className="space-y-2">
      <QueryFallback query={sessions} label="sessions" />
      {sessions.data === undefined ? null : (
        <ul aria-label="Sessions" className="divide-y divide-border text-sm">
          {sessions.data.map((session) => (
            <li key={session.session_id} className="flex flex-wrap items-center gap-2 py-2">
              <span className="flex-1">
                <span className="font-medium">{describeUserAgent(session.user_agent)}</span>
                {session.current ? " · This browser" : null} · Signed in{" "}
                <LocalTime value={session.created_at} />
                {session.current ? (
                  " · Active now"
                ) : (
                  <>
                    {" "}
                    · Last active <LocalTime value={session.last_seen_at} />
                  </>
                )}
              </span>
              {session.current ? null : (
                <Button
                  size="sm"
                  variant="outline"
                  aria-label={`Sign out ${describeUserAgent(session.user_agent)}`}
                  onClick={() => void revokeOne(session.session_id)}
                >
                  Sign out
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {others.length === 0 ? null : (
        <Button variant="outline" onClick={() => void revokeOthers(others)}>
          Sign out all other sessions
        </Button>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </div>
  );
}

// --- update check --------------------------------------------------------------------------------------

function UpdateCheckSection({ state }: { state: SettingsState }) {
  const client = useApi();
  const update = useSettingsUpdate();
  const [error, setError] = useState<string | null>(null);

  async function toggle(enabled: boolean) {
    setError(null);
    const { data, error: failure } = await client.PUT("/api/settings/update-check", {
      body: { enabled },
    });
    if (data === undefined) setError(errorMessage(failure, "The update check was not changed."));
    else update({ update_check: data });
  }

  return (
    <Section title="Update check">
      <SwitchField
        label="Check for new MIA versions"
        checked={state.update_check.enabled}
        onCheckedChange={(next) => void toggle(next)}
      />
      <p className="text-sm text-muted-foreground">
        Off by default. MIA sends no telemetry; with the check off it makes no request for it. When
        on, it asks api.github.com for the newest release once a day.
      </p>
      <UpdateCheckAnswer check={state.update_check} />
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </Section>
  );
}

function UpdateCheckAnswer({ check }: { check: SettingsState["update_check"] }) {
  if (!check.enabled || !check.checked_at) return null;
  const checked = (
    <>
      checked <LocalTime value={check.checked_at} />
    </>
  );
  if (check.error) {
    return (
      <p className="text-sm text-muted-foreground">
        Last check failed ({check.error}), {checked}.
      </p>
    );
  }
  if (!check.latest_version) return null;
  return (
    <p className="text-sm">
      {check.newer
        ? `MIA ${check.latest_version} is available`
        : `This is the newest version (${check.latest_version})`}
      , {checked}.
      {check.newer && check.release_url ? (
        <>
          {" "}
          <a className="underline" href={check.release_url} rel="noreferrer" target="_blank">
            Release notes
          </a>
        </>
      ) : null}
    </p>
  );
}

// --- files agents cannot access: the repo read deny list (P8.03) -----------------------------------------------------------------------

function RepoReadDenySection() {
  const deny = useRepoReadDeny();
  return (
    <Section title="Files agents cannot access">
      <p className="text-sm">
        Agents never read, search or list these files in connected repositories. The built-in list
        covers environment files, keys, certificates and keystores; add your own patterns below.
      </p>
      <QueryFallback query={deny} label="the protected files" />
      {deny.data === undefined ? null : (
        <ReadDenyForm built={deny.data.built_in} extra={deny.data.extra} />
      )}
    </Section>
  );
}

function ReadDenyForm({ built, extra }: { built: string[]; extra: string[] }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const [text, setText] = useState(extra.join("\n"));
  const [saved, setSaved] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function save(event: SyntheticEvent) {
    event.preventDefault();
    setSaved(null);
    setError(null);
    const patterns = text
      .split("\n")
      .map((line) => line.trim())
      .filter((line) => line !== "");
    const { data, error: failure } = await client.PUT("/api/github/read-deny", {
      body: { extra: patterns },
    });
    if (data === undefined)
      setError(errorMessage(failure, "Couldn't save the protected files. Try again."));
    else {
      queryClient.setQueryData(READ_DENY_QUERY_KEY, data);
      setText(data.extra.join("\n"));
      setSaved("Protected files saved.");
    }
  }

  return (
    <>
      <div className="space-y-1 text-sm text-muted-foreground">
        <p>Built in:</p>
        {/* V-35: each pattern is one chip that wraps as a whole, never mid-word */}
        <ul className="flex flex-wrap gap-1.5" aria-label="Built-in protected files">
          {built.map((pattern) => (
            <li
              key={pattern}
              className="rounded-md border border-border bg-muted px-1.5 py-0.5 font-mono text-xs break-normal whitespace-nowrap text-foreground"
            >
              {pattern}
            </li>
          ))}
        </ul>
      </div>
      <form className="space-y-2" onSubmit={(event) => void save(event)}>
        <Field label="Your patterns, one per line (a name such as *.secret, or a path such as config/prod/*)">
          {(id) => (
            <textarea
              id={id}
              rows={4}
              className="w-full rounded-md border border-border bg-background p-2 font-mono text-sm"
              value={text}
              onChange={(event) => {
                setText(event.target.value);
              }}
            />
          )}
        </Field>
        <Button type="submit">Save patterns</Button>
      </form>
      <Outcome saved={saved} error={error} />
    </>
  );
}

// --- logs ----------------------------------------------------------------------------------------------

function LogsSection() {
  const [level, setLevel] = useState<LogLevel>("INFO");
  const logs = useLogs(level);
  return (
    <Section title="Logs">
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Lowest level">
          {(id) => (
            <select
              id={id}
              className="h-9 rounded-md border-2 border-input bg-card px-2 text-sm"
              value={level}
              onChange={(event) => {
                setLevel(event.target.value as LogLevel);
              }}
            >
              {LOG_LEVELS.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          )}
        </Field>
        <Button variant="outline" onClick={() => void logs.refetch()}>
          Refresh
        </Button>
      </div>
      <QueryFallback query={logs} label="logs" />
      {logs.data === undefined ? null : logs.data.records.length === 0 ? (
        <p className="text-sm text-muted-foreground">No log records at this level.</p>
      ) : (
        <>
          <p className="text-sm text-muted-foreground">
            The newest records of the running service, newest first; it keeps the last{" "}
            {String(logs.data.capacity)} in memory. Secrets are redacted.
          </p>
          <ol aria-label="Log records" className="space-y-1 font-mono text-xs">
            {logs.data.records.map((record) => (
              <li key={record.seq} className="break-words whitespace-pre-wrap">
                {record.time.slice(0, 19).replace("T", " ")} {record.level} {record.logger}:{" "}
                {record.message}
              </li>
            ))}
          </ol>
        </>
      )}
    </Section>
  );
}

// --- about ---------------------------------------------------------------------------------------------

function AboutSection({ state }: { state: SettingsState }) {
  const about = state.about;
  return (
    <Section title="About">
      {/* P11.29: a low open-file limit makes a lake of many pull files fail to open */}
      {about.open_file_warning ? (
        <Alert variant="warning" role="note">
          <TriangleAlert aria-hidden="true" />
          <AlertTitle>The open-file limit of this server is low.</AlertTitle>
          <AlertDescription>
            <p>{about.open_file_warning}</p>
          </AlertDescription>
        </Alert>
      ) : null}
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
        <dt className="text-muted-foreground">Version</dt>
        <dd>
          {about.name} {about.version}
        </dd>
        <dt className="text-muted-foreground">License</dt>
        <dd>{about.license}</dd>
        <dt className="text-muted-foreground">Data folder</dt>
        <dd className="font-mono break-all">{about.data_dir}</dd>
        <dt className="text-muted-foreground">Data</dt>
        <dd>
          {about.published_at === null ? (
            "None synced yet"
          ) : (
            <>
              Last updated <LocalTime value={about.published_at} />
            </>
          )}
        </dd>
      </dl>
      {/* V-34: the internals stay available for support, out of the way */}
      <details className="text-sm">
        <summary className="cursor-pointer font-medium">Technical details</summary>
        <dl className="mt-2 grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1">
          <dt className="text-muted-foreground">State schema</dt>
          <dd className="font-mono">{about.state_revision ?? "not created"}</dd>
          <dt className="text-muted-foreground">Storage format</dt>
          <dd className="font-mono">{String(about.lake_format_version)}</dd>
          <dt className="text-muted-foreground">Last upgrade</dt>
          <dd>{about.last_upgrade ?? "none"}</dd>
          <dt className="text-muted-foreground">Open-file limit</dt>
          <dd className="font-mono">
            {about.open_file_limit == null ? "unlimited" : String(about.open_file_limit)}
          </dd>
          <dt className="text-muted-foreground">Published snapshot</dt>
          <dd className="font-mono">
            {about.generation === null ? "none" : String(about.generation)}
          </dd>
        </dl>
      </details>
      <p className="text-sm text-muted-foreground">
        MIA serves your data to your agents; it computes no metric of its own.
      </p>
    </Section>
  );
}
