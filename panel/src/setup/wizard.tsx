// SPDX-License-Identifier: AGPL-3.0-only

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { type SyntheticEvent, type ReactNode, useEffect, useId, useRef, useState } from "react";

import {
  type AgentToken,
  type SetupState,
  setCsrfToken,
  type TotpEnrollmentInfo,
} from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { AUTH_QUERY_KEY, SETUP_QUERY_KEY, useProject } from "@/api/queries";
import { ErrorText, Field } from "@/components/form";
import { splitList } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { AppsEditor } from "@/projects/apps-editor";
import { PROJECT_STEPS, STEPS, type StepNumber } from "@/setup/steps";
import { SourceCards } from "@/sources/source-cards";

const PASSWORD_MIN = 12;
const KEY_FILE_NAME = "mia_master_key";
const AGENT_QUESTION = "What's connected in MIA and how fresh is the data?";
const CLIENT_LABELS: Record<string, string> = {
  claude_code: "Claude Code",
  cursor: "Cursor",
  codex: "Codex",
  gemini_cli: "Gemini CLI",
};

function Progress({ step, demo }: { step: StepNumber; demo: boolean }) {
  return (
    <nav aria-label="Setup progress">
      <ol className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
        {STEPS.map((name, index) => {
          const number = (index + 1) as StepNumber;
          const skipped = demo && PROJECT_STEPS.includes(number);
          return (
            <li
              key={name}
              aria-current={number === step ? "step" : undefined}
              className={
                number === step
                  ? "font-semibold text-foreground"
                  : skipped
                    ? "text-muted-foreground line-through"
                    : "text-muted-foreground"
              }
            >
              {number}. {name}
              {skipped ? <span className="sr-only"> (skipped in demo mode)</span> : null}
            </li>
          );
        })}
      </ol>
    </nav>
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
      <Button onClick={onNext}>Start setup</Button>
    </>
  );
}

// --- 2. admin password (+ optional TOTP) -----------------------------------------------------------------

function PasswordStep({ onNext }: { onNext: () => void }) {
  const client = useApi();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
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
      body: { password },
    });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(failure, "The password could not be saved."));
      return;
    }
    setCsrfToken(data.csrf_token);
    setSaved(true);
  }

  if (saved) return <TotpOffer password={password} onNext={onNext} />;
  return (
    <form className="space-y-4" onSubmit={(event) => void submit(event)} noValidate>
      <p>This password protects the panel. MIA has a single admin.</p>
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
      <Button type="submit" disabled={busy}>
        Save password
      </Button>
    </form>
  );
}

function TotpOffer({ password, onNext }: { password: string; onNext: () => void }) {
  const client = useApi();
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
    if (response.ok) setEnabled(true);
    else setError(errorMessage(failure, "That code was not accepted."));
  }

  return (
    <div className="space-y-4">
      <p role="status">The password is saved and you are signed in.</p>
      <h3 className="text-lg font-semibold">Two-factor sign-in (optional)</h3>
      {enabled ? (
        <p role="status">Two-factor sign-in is on. Sign-ins now also ask for a code.</p>
      ) : enrollment === null ? (
        <>
          <p>Ask for a code from an authenticator app at every sign-in.</p>
          <Button variant="outline" onClick={() => void begin()}>
            Set up two-factor sign-in
          </Button>
        </>
      ) : (
        <form className="space-y-3" onSubmit={(event) => void confirm(event)}>
          <p>
            Add this secret to your authenticator app. It is shown only now.{" "}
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
          <Button type="submit" variant="outline">
            Turn on two-factor sign-in
          </Button>
        </form>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <div>
        <Button onClick={onNext}>{enabled || enrollment !== null ? "Continue" : "Skip"}</Button>
      </div>
    </div>
  );
}

// --- 3. master key -----------------------------------------------------------------------------------------

function saveFile(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = name;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

function MasterKeyStep({ setup, onNext }: { setup: SetupState; onNext: () => void }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const key = setup.master_key;
  const [downloaded, setDownloaded] = useState(false);
  const [stored, setStored] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const storedId = useId();

  async function download() {
    setError(null);
    const { data, error: failure } = await client.POST("/api/setup/master-key", {
      parseAs: "blob",
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The key could not be downloaded."));
      return;
    }
    saveFile(data, KEY_FILE_NAME);
    setDownloaded(true);
    await queryClient.invalidateQueries({ queryKey: SETUP_QUERY_KEY });
  }

  if (!key.generated) {
    return (
      <>
        <p>
          You supplied the master key (key id <code>{key.key_id}</code>), so MIA has nothing to
          download. Keep your copy backed up: it opens your saved credentials and your backups.
        </p>
        <Button onClick={onNext}>Continue</Button>
      </>
    );
  }
  return (
    <>
      <p>
        MIA generated a master key (key id <code>{key.key_id}</code>). It encrypts every credential
        you save.
      </p>
      <p role="note" className="rounded-md border border-border p-3 font-medium">
        Back up this key; if you lose it, you will have to re-enter your credentials.
      </p>
      {downloaded ? (
        <p role="status">Downloaded as {KEY_FILE_NAME}. This was the only download.</p>
      ) : key.downloadable ? (
        <div className="space-y-2">
          <p>The key can be downloaded once.</p>
          <Button onClick={() => void download()}>Download the master key</Button>
        </div>
      ) : (
        <p>
          The key file was already downloaded{key.downloaded_at ? ` (${key.downloaded_at})` : ""}.
        </p>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <div className="flex items-center gap-2">
        <input
          id={storedId}
          type="checkbox"
          className="size-4"
          checked={stored}
          onChange={(event) => {
            setStored(event.target.checked);
          }}
        />
        <label htmlFor={storedId}>I have stored the key file in a safe place</label>
      </div>
      <Button onClick={onNext} disabled={!stored}>
        Continue
      </Button>
    </>
  );
}

// --- 4. demo or source ---------------------------------------------------------------------------------------

function ModeStep({
  setup,
  onSetup,
  onNext,
}: {
  setup: SetupState;
  onSetup: (state: SetupState) => void;
  onNext: (mode: "demo" | "connect") => void;
}) {
  const client = useApi();
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const loading = setup.mode === "demo" && setup.demo.status === "running";
  // Poll while the demo data loads in the background.
  const { data: polled } = useQuery({
    queryKey: SETUP_QUERY_KEY,
    queryFn: async () => {
      const { data, error: failure } = await client.GET("/api/setup");
      if (data === undefined) throw new Error(errorMessage(failure, "setup state unavailable"));
      return data;
    },
    enabled: loading,
    refetchInterval: (query) => (query.state.data?.demo.status === "running" ? 1000 : false),
    initialData: setup,
  });
  const current = loading ? polled : setup;
  const demo = current.mode === "demo" ? current.demo : null;

  async function choose(mode: "demo" | "connect") {
    setError(null);
    const { data, error: failure } = await client.POST("/api/setup/mode", { body: { mode } });
    if (data === undefined) {
      setError(errorMessage(failure, "The choice could not be saved."));
      return;
    }
    queryClient.setQueryData(SETUP_QUERY_KEY, data);
    onSetup(data);
    if (mode === "connect") onNext("connect");
  }

  if (demo !== null && demo.status === "running") {
    return (
      <p role="status" aria-live="polite">
        Loading the demo data and building the warehouse. This takes a minute or two.
      </p>
    );
  }
  if (demo !== null && demo.status === "done") {
    return (
      <>
        <p role="status">
          The demo data is loaded: three demo projects with their apps, sources and twelve months of
          data. You can remove it later.
        </p>
        <Button
          onClick={() => {
            onSetup(current);
            onNext("demo");
          }}
        >
          Continue
        </Button>
      </>
    );
  }
  return (
    <>
      <p>Start with a realistic demo data set, or connect your first real source.</p>
      {demo !== null && demo.status === "failed" ? (
        <ErrorText>The demo data could not be loaded: {demo.error ?? "unknown error"}</ErrorText>
      ) : null}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <div className="flex flex-wrap gap-3">
        <Button onClick={() => void choose("demo")}>
          {demo !== null && demo.status === "failed"
            ? "Try the demo data again"
            : "Try with demo data"}
        </Button>
        <Button variant="outline" onClick={() => void choose("connect")}>
          Connect a source
        </Button>
      </div>
    </>
  );
}

// --- 5. first project ------------------------------------------------------------------------------------------

function ProjectStep({
  projectId,
  onSetup,
  onNext,
}: {
  projectId: string | null;
  onSetup: (state: SetupState) => void;
  onNext: () => void;
}) {
  const client = useApi();
  const [name, setName] = useState("");
  const [aliases, setAliases] = useState("");
  const [error, setError] = useState<string | null>(null);

  if (projectId !== null) return <FirstProjectApps projectId={projectId} onNext={onNext} />;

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
    onSetup(data);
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
        label="Aliases"
        hint="Other names your agent may use for it, separated by commas (for example: notes, snap)."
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
      <Button type="submit">Create the project</Button>
    </form>
  );
}

/** Step 5, second half: the project's apps, with the same editor as the project's Apps tab. */
function FirstProjectApps({ projectId, onNext }: { projectId: string; onNext: () => void }) {
  const project = useProject(projectId);
  return (
    <div className="space-y-4">
      <p>
        Add the project&apos;s iOS and Android apps, from a store connection or by bundle/package
        name. You can add more later on the project&apos;s Apps tab.
      </p>
      {project.isError ? <ErrorText>{project.error.message}</ErrorText> : null}
      {project.data === undefined ? null : <AppsEditor detail={project.data} />}
      <Button onClick={onNext}>Continue</Button>
    </div>
  );
}

// --- 6. sources ----------------------------------------------------------------------------------------------

function SourcesStep({ projectId, onNext }: { projectId: string | null; onNext: () => void }) {
  return (
    <>
      <p>
        Connect the project&apos;s sources in this order. A project-level source takes a key; an
        account-level source is connected once (or an existing connection is chosen) and the part
        that belongs to this project is marked.
      </p>
      {projectId === null ? (
        <ErrorText>Create the first project before its sources.</ErrorText>
      ) : (
        <SourceCards projectId={projectId} />
      )}
      <p className="text-sm text-muted-foreground">
        You can add sources at any time on the project&apos;s Sources tab.
      </p>
      <Button onClick={onNext}>Continue</Button>
    </>
  );
}

// --- 7. GitHub -----------------------------------------------------------------------------------------------

function GithubStep({ onNext }: { onNext: () => void }) {
  return (
    <>
      <p>
        Connect the project&apos;s GitHub repository so your agent can read the code next to the
        data. This step is optional; repositories are connected on the project&apos;s Repos tab.
      </p>
      <Button onClick={onNext}>Skip for now</Button>
    </>
  );
}

// --- 8. connect your agent ------------------------------------------------------------------------------------

function CopyBlock({ label, text }: { label: string; text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between gap-2">
        <h4 className="font-medium">{label}</h4>
        <Button
          size="sm"
          variant="outline"
          aria-label={`Copy the ${label} configuration`}
          onClick={() => {
            void navigator.clipboard.writeText(text).then(() => {
              setCopied(true);
            });
          }}
        >
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
      {/* A long line scrolls sideways: the region is focusable so keyboard users can scroll it too. */}
      <pre
        tabIndex={0}
        role="region"
        aria-label={`${label} configuration`}
        className="overflow-x-auto rounded-md bg-muted p-3 text-xs focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
      >
        {text}
      </pre>
    </div>
  );
}

function AgentStep({ onSetup, onNext }: { onSetup: (s: SetupState) => void; onNext: () => void }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const [token, setToken] = useState<AgentToken | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function create() {
    setError(null);
    const { data, error: failure } = await client.POST("/api/setup/agent-token", {
      body: { name: "setup wizard" },
    });
    if (data === undefined) setError(errorMessage(failure, "The token could not be created."));
    else setToken(data);
  }

  async function finish() {
    setError(null);
    const { data, error: failure } = await client.POST("/api/setup/complete");
    if (data === undefined) {
      setError(errorMessage(failure, "The setup could not be finished."));
      return;
    }
    onSetup(data);
    // The cached auth status still says "setup required" from the first page load and the cached setup
    // state says "not completed": refresh both, or "Open the panel" would send the owner back to step 1.
    queryClient.setQueryData(SETUP_QUERY_KEY, data);
    await queryClient.invalidateQueries({ queryKey: AUTH_QUERY_KEY });
    onNext();
  }

  return (
    <>
      <p>Create a read token for your agent and paste the configuration into your client.</p>
      {token === null ? (
        <Button onClick={() => void create()}>Create a token</Button>
      ) : (
        <div className="space-y-4">
          <p role="note" className="rounded-md border border-border p-3 font-medium">
            The token is shown only now; MIA keeps only its hash.
          </p>
          <p>
            Endpoint: <code>{token.endpoint}</code>
          </p>
          {Object.entries(token.snippets).map(([clientId, snippet]) => (
            <CopyBlock key={clientId} label={CLIENT_LABELS[clientId] ?? clientId} text={snippet} />
          ))}
        </div>
      )}
      <section aria-labelledby="remote-agents" className="space-y-1">
        <h3 id="remote-agents" className="text-lg font-semibold">
          claude.ai and ChatGPT
        </h3>
        <p>
          {token?.public_url
            ? `Remote clients reach MIA at ${token.public_url}.`
            : "Remote clients need a public HTTPS address: set the public URL in Settings."}{" "}
          Then add MIA as a custom connector in claude.ai or ChatGPT with the endpoint above and
          sign in with OAuth.
        </p>
      </section>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <Button onClick={() => void finish()}>Finish setup</Button>
    </>
  );
}

// --- 9. done ---------------------------------------------------------------------------------------------

function DoneStep() {
  return (
    <>
      <p>MIA is ready. Ask your agent:</p>
      <blockquote className="border-l-4 border-border pl-4 text-lg italic">
        {AGENT_QUESTION}
      </blockquote>
      <Button asChild>
        <Link to="/">Open the panel</Link>
      </Button>
    </>
  );
}

// --- the wizard --------------------------------------------------------------------------------------------

export function SetupWizard({
  initialStep,
  initialSetup,
}: {
  initialStep: StepNumber;
  initialSetup: SetupState | null;
}) {
  const client = useApi();
  const [step, setStep] = useState<StepNumber>(initialStep);
  const [setup, setSetup] = useState<SetupState | null>(initialSetup);
  const [error, setError] = useState<string | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const first = useRef(true);

  useEffect(() => {
    // Move focus to the new step's heading so keyboard and screen reader users follow the wizard.
    if (first.current) {
      first.current = false;
      return;
    }
    heading.current?.focus();
  }, [step]);

  async function afterPassword() {
    const { data, error: failure } = await client.GET("/api/setup");
    if (data === undefined) {
      setError(errorMessage(failure, "The setup state could not be loaded."));
      return;
    }
    setError(null);
    setSetup(data);
    setStep(3);
  }

  const demo = setup?.mode === "demo";
  let body: ReactNode;
  if (step === 1) {
    body = (
      <WelcomeStep
        onNext={() => {
          setStep(2);
        }}
      />
    );
  } else if (step === 2) {
    body = <PasswordStep onNext={() => void afterPassword()} />;
  } else if (setup === null) {
    body = <ErrorText>{error ?? "The setup state could not be loaded."}</ErrorText>;
  } else if (step === 3) {
    body = (
      <MasterKeyStep
        setup={setup}
        onNext={() => {
          setStep(4);
        }}
      />
    );
  } else if (step === 4) {
    body = (
      <ModeStep
        setup={setup}
        onSetup={setSetup}
        onNext={(mode) => {
          setStep(mode === "demo" ? 8 : 5);
        }}
      />
    );
  } else if (step === 5) {
    body = (
      <ProjectStep
        projectId={setup.project_id}
        onSetup={setSetup}
        onNext={() => {
          setStep(6);
        }}
      />
    );
  } else if (step === 6) {
    body = (
      <SourcesStep
        projectId={setup.project_id}
        onNext={() => {
          setStep(7);
        }}
      />
    );
  } else if (step === 7) {
    body = (
      <GithubStep
        onNext={() => {
          setStep(8);
        }}
      />
    );
  } else if (step === 8) {
    body = (
      <AgentStep
        onSetup={setSetup}
        onNext={() => {
          setStep(9);
        }}
      />
    );
  } else {
    body = <DoneStep />;
  }

  return (
    <section className="space-y-6" aria-labelledby="setup-step-heading">
      <header className="space-y-3">
        <p className="text-sm text-muted-foreground">
          MIA setup · Step {step} of {STEPS.length}
        </p>
        <Progress step={step} demo={demo} />
        <h1 id="setup-step-heading" ref={heading} tabIndex={-1} className="text-2xl font-semibold">
          {STEPS[step - 1]}
        </h1>
      </header>
      <div className="space-y-4">{body}</div>
    </section>
  );
}
