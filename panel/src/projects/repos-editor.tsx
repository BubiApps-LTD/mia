// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { type SyntheticEvent, useState } from "react";

import type {
  GitHubConnectionInfo,
  GitHubRepoInfo,
  ProjectRepoCreate,
  ProjectRepoInfo,
} from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import {
  CONNECTIONS_QUERY_KEY,
  GITHUB_QUERY_KEY,
  projectQueryKey,
  projectReposQueryKey,
  useGitHubConnections,
  useProjectRepos,
} from "@/api/queries";
import { EmptyState, QueryFallback } from "@/components/states";
import { ErrorText, Field } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn, splitList } from "@/lib/utils";
import { type CitedRepoFile, githubFileUrl } from "@/projects/repo-source";
import { SELECT_CLASS } from "@/projects/shared";
import {
  Table,
  TableHeader,
  TableBody,
  TableRow,
  TableHead,
  TableCell,
  TableCaption,
} from "@/components/ui/table";

type Role = ProjectRepoCreate["role"];
const ROLES: Record<Role, string> = { app: "App", backend: "Backend", shared: "Shared package" };
const TOKEN_GUIDE =
  "https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens#creating-a-fine-grained-personal-access-token";

/** `2027-01-31T00:00:00Z` → `2027-01-31`; no expiry is said so. */
function expiry(connection: GitHubConnectionInfo): string {
  return connection.expires_at === null
    ? "no expiry"
    : `expires ${connection.expires_at.slice(0, 10)}`;
}

/**
 * The project's GitHub repositories (P8.01): the repositories bound to it with their role and monorepo
 * paths, the GitHub tokens they are read through (with their expiry) and the forms to add both. The
 * project's Repos tab and setup wizard step 7 show this same editor.
 */
export function ReposEditor({
  projectId,
  cited,
}: {
  projectId: string;
  cited?: CitedRepoFile | undefined;
}) {
  const repos = useProjectRepos(projectId);
  const connections = useGitHubConnections();
  return (
    <div className="space-y-8">
      <section className="space-y-3" aria-label="Repositories">
        <QueryFallback query={repos} label="repositories" />
        {repos.data === undefined || cited === undefined ? null : (
          <CitedFile cited={cited} repos={repos.data} />
        )}
        {repos.data === undefined ? null : (
          <RepoTable
            projectId={projectId}
            repos={repos.data}
            citedRepo={cited === undefined ? undefined : findRepo(repos.data, cited.repo)?.repo}
          />
        )}
      </section>
      <QueryFallback query={connections} label="GitHub connections" />
      {connections.data === undefined ? null : (
        <>
          {connections.data.length === 0 ? null : (
            <AddRepoForm projectId={projectId} connections={connections.data} />
          )}
          <TokenSection connections={connections.data} />
        </>
      )}
    </div>
  );
}

/** The bound repository a citation names; GitHub names are case-insensitive. */
function findRepo(repos: ProjectRepoInfo[], name: string): ProjectRepoInfo | undefined {
  const wanted = name.toLowerCase();
  return repos.find((r) => r.repo.toLowerCase() === wanted);
}

/** P19.10: the repository and file a memory note cites, with the file on GitHub when the repo is bound. */
function CitedFile({ cited, repos }: { cited: CitedRepoFile; repos: ProjectRepoInfo[] }) {
  const bound = findRepo(repos, cited.repo);
  const what =
    cited.path === undefined
      ? (bound?.repo ?? cited.repo)
      : `${cited.path} in ${bound?.repo ?? cited.repo}`;
  return (
    <section
      aria-labelledby="cited-file"
      className="space-y-1 rounded-md border border-border bg-muted/40 p-3 text-sm"
    >
      <h3 id="cited-file" className="font-semibold">
        Cited file
      </h3>
      {bound === undefined ? (
        <p>
          <span className="font-mono">{what}</span>, which is not connected to this project.
        </p>
      ) : (
        <p>
          <span className="font-mono">{what}</span>
          {cited.path === undefined ? null : (
            <>
              {" · "}
              <a
                href={githubFileUrl(bound.repo, bound.default_branch, cited.path)}
                target="_blank"
                rel="noreferrer"
                className="text-primary underline"
              >
                {`Open ${cited.path} on GitHub`}
              </a>
            </>
          )}
        </p>
      )}
    </section>
  );
}

function useRepoUpdate(projectId: string) {
  const queryClient = useQueryClient();
  return (repos: ProjectRepoInfo[]) => {
    queryClient.setQueryData(projectReposQueryKey(projectId), repos);
    // the repo part of the GitHub connection is a binding of the project (Sources tab, Connections page)
    void queryClient.invalidateQueries({ queryKey: projectQueryKey(projectId), exact: true });
    void queryClient.invalidateQueries({ queryKey: CONNECTIONS_QUERY_KEY });
  };
}

function RepoTable({
  projectId,
  repos,
  citedRepo,
}: {
  projectId: string;
  repos: ProjectRepoInfo[];
  citedRepo?: string | undefined;
}) {
  const client = useApi();
  const update = useRepoUpdate(projectId);
  const [error, setError] = useState<string | null>(null);

  async function remove(repo: ProjectRepoInfo) {
    setError(null);
    const [owner = "", name = ""] = repo.repo.split("/");
    const { data, error: failure } = await client.DELETE(
      "/api/projects/{project_id}/repos/{owner}/{name}",
      { params: { path: { project_id: projectId, owner, name } } },
    );
    if (data === undefined) {
      setError(errorMessage(failure, "The repository could not be removed."));
      return;
    }
    update(data);
  }

  if (repos.length === 0) {
    return (
      <p className="text-muted-foreground">
        No repository is connected to this project yet. Connect a GitHub token, then add the
        project&apos;s repositories so your agent can read the code next to the data.
      </p>
    );
  }
  return (
    <>
      <Table className="w-full text-left text-sm">
        <TableCaption className="sr-only">Repositories of this project</TableCaption>
        <TableHeader>
          <TableRow className="border-b border-border">
            <TableHead scope="col" className="py-2 whitespace-normal">
              Repository
            </TableHead>
            <TableHead className="whitespace-normal" scope="col">
              Role
            </TableHead>
            <TableHead className="whitespace-normal" scope="col">
              Paths
            </TableHead>
            <TableHead className="whitespace-normal" scope="col">
              Default branch
            </TableHead>
            <TableHead className="whitespace-normal" scope="col">
              Token
            </TableHead>
            <TableHead className="whitespace-normal" scope="col">
              <span className="sr-only">Actions</span>
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {repos.map((r) => (
            <TableRow
              key={r.repo}
              aria-current={r.repo === citedRepo ? "true" : undefined}
              className={cn("border-b border-border", r.repo === citedRepo && "bg-primary/10")}
            >
              <TableCell className="py-2 font-mono whitespace-normal">{r.repo}</TableCell>
              <TableCell className="whitespace-normal">{ROLES[r.role]}</TableCell>
              <TableCell className="font-mono whitespace-normal">
                {r.paths.length === 0 ? "whole repository" : r.paths.join(", ")}
              </TableCell>
              <TableCell className="font-mono whitespace-normal">{r.default_branch}</TableCell>
              <TableCell className="whitespace-normal">{r.connection_name}</TableCell>
              <TableCell className="text-right whitespace-normal">
                <Button
                  variant="outline"
                  size="sm"
                  aria-label={`Remove ${r.repo}`}
                  onClick={() => void remove(r)}
                >
                  Remove
                </Button>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </>
  );
}

function AddRepoForm({
  projectId,
  connections,
}: {
  projectId: string;
  connections: GitHubConnectionInfo[];
}) {
  const client = useApi();
  const update = useRepoUpdate(projectId);
  const [connection, setConnection] = useState(connections[0]?.connection_id ?? "");
  const [repo, setRepo] = useState("");
  const [role, setRole] = useState<Role>("app");
  const [paths, setPaths] = useState("");
  const [found, setFound] = useState<GitHubRepoInfo[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

  async function load() {
    setError(null);
    const { data, error: failure } = await client.GET(
      "/api/github/connections/{connection_id}/repos",
      { params: { path: { connection_id: connection } } },
    );
    if (data === undefined) {
      setError(errorMessage(failure, "The repositories could not be listed."));
      return;
    }
    setFound(data);
    if (repo === "" && data[0] !== undefined) setRepo(data[0].full_name);
  }

  async function add(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    setSaved(null);
    if (!/^[^/\s]+\/[^/\s]+$/.test(repo.trim())) {
      setError("Enter the repository as owner/name.");
      return;
    }
    const { data, error: failure } = await client.POST("/api/projects/{project_id}/repos", {
      params: { path: { project_id: projectId } },
      body: { connection_id: connection, repo: repo.trim(), role, paths: splitList(paths) },
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The repository could not be added."));
      return;
    }
    setSaved(repo.trim());
    setRepo("");
    setPaths("");
    update(data);
  }

  return (
    <form
      className="space-y-3 rounded-md border border-border p-4"
      onSubmit={(event) => void add(event)}
      noValidate
      aria-label="Add repository"
    >
      <h3 className="font-semibold">Add repository</h3>
      <Field label="GitHub token">
        {(id) => (
          <select
            id={id}
            className={SELECT_CLASS}
            value={connection}
            onChange={(event) => {
              setConnection(event.target.value);
              setFound(null);
            }}
          >
            {connections.map((c) => (
              <option key={c.connection_id} value={c.connection_id}>
                {c.display_name} ({expiry(c)})
              </option>
            ))}
          </select>
        )}
      </Field>
      {found === null ? (
        <Button type="button" variant="outline" onClick={() => void load()}>
          List the token&apos;s repositories
        </Button>
      ) : (
        <p className="text-sm text-muted-foreground" role="status">
          The token reads {found.length} {found.length === 1 ? "repository" : "repositories"}.
        </p>
      )}
      <Field label="Repository" hint="owner/name, for example acme/notes-ios.">
        {(id, hintId) => (
          <>
            <Input
              id={id}
              aria-describedby={hintId}
              list={found === null ? undefined : `${id}-options`}
              autoComplete="off"
              spellCheck={false}
              value={repo}
              onChange={(event) => {
                setRepo(event.target.value);
              }}
            />
            {found === null ? null : (
              <datalist id={`${id}-options`}>
                {found.map((r) => (
                  <option key={r.full_name} value={r.full_name} />
                ))}
              </datalist>
            )}
          </>
        )}
      </Field>
      <Field label="Role">
        {(id) => (
          <select
            id={id}
            className={SELECT_CLASS}
            value={role}
            onChange={(event) => {
              setRole(event.target.value as Role);
            }}
          >
            {(Object.keys(ROLES) as Role[]).map((r) => (
              <option key={r} value={r}>
                {ROLES[r]}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field
        label="Paths"
        hint="For a monorepo, the folders of this project separated by commas (for example apps/ios, packages/ui). Leave empty for the whole repository."
      >
        {(id, hintId) => (
          <Input
            id={id}
            aria-describedby={hintId}
            autoComplete="off"
            spellCheck={false}
            value={paths}
            onChange={(event) => {
              setPaths(event.target.value);
            }}
          />
        )}
      </Field>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      {saved === null ? null : <p role="status">Added {saved}.</p>}
      <Button type="submit">Add repository</Button>
    </form>
  );
}

function TokenSection({ connections }: { connections: GitHubConnectionInfo[] }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const [token, setToken] = useState("");
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function connect(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    if (!token.trim().startsWith("github_pat_")) {
      setError("Paste a fine-grained personal access token; it starts with github_pat_.");
      return;
    }
    const { data, error: failure } = await client.POST("/api/github/connections", {
      body: { token: token.trim(), display_name: name.trim() === "" ? null : name.trim() },
    });
    setToken(""); // never kept in the page once sent (U-08)
    if (data === undefined) {
      setError(errorMessage(failure, "The token could not be connected."));
      return;
    }
    setName("");
    await queryClient.invalidateQueries({ queryKey: GITHUB_QUERY_KEY });
    void queryClient.invalidateQueries({ queryKey: CONNECTIONS_QUERY_KEY });
  }

  return (
    <section className="space-y-3" aria-labelledby="github-tokens">
      <h3 id="github-tokens" className="font-semibold">
        GitHub tokens
      </h3>
      {connections.length === 0 ? (
        <EmptyState
          compact
          title="No GitHub token is connected yet"
          ask="Ask your agent to connect GitHub; it sends you a page for a read-only token."
          steps={["Or add a token yourself with the form below."]}
        />
      ) : (
        <ul className="space-y-1 text-sm" aria-label="GitHub tokens">
          {connections.map((c) => (
            <li key={c.connection_id} className="space-y-1">
              <span>
                {c.display_name} · {expiry(c)}
                {c.status === "active" ? null : ` · ${c.status}`}
              </span>
              <RenewToken connection={c} />
            </li>
          ))}
        </ul>
      )}
      <form
        className="space-y-3 rounded-md border border-border p-4"
        onSubmit={(event) => void connect(event)}
        noValidate
        aria-label="Connect GitHub token"
      >
        <p className="text-sm">
          Create a{" "}
          <a href={TOKEN_GUIDE} target="_blank" rel="noreferrer" className="underline">
            fine-grained personal access token
          </a>{" "}
          with <strong>Contents</strong> and <strong>Metadata</strong> set to read-only. Each token
          covers one GitHub user or organization; add one per organization.
        </p>
        <Badge variant="muted">Read-only: MIA never writes to your repositories</Badge>
        <Field label="Name (optional)" hint="For example the organization's name.">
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
        <Field label="Token">
          {(id) => (
            <Input
              id={id}
              type="password"
              autoComplete="off"
              value={token}
              onChange={(event) => {
                setToken(event.target.value);
              }}
            />
          )}
        </Field>
        {error === null ? null : <ErrorText>{error}</ErrorText>}
        <Button type="submit">Connect token</Button>
      </form>
    </section>
  );
}

/** Replace an expiring token; the new one is tested on GitHub before it is saved. */
function RenewToken({ connection }: { connection: GitHubConnectionInfo }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const [token, setToken] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  async function renew(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    setSaved(false);
    const { data, error: failure } = await client.PUT(
      "/api/github/connections/{connection_id}/token",
      {
        params: { path: { connection_id: connection.connection_id } },
        body: { token: token.trim() },
      },
    );
    setToken("");
    if (data === undefined) {
      setError(errorMessage(failure, "The token could not be replaced."));
      return;
    }
    setSaved(true);
    void queryClient.invalidateQueries({ queryKey: GITHUB_QUERY_KEY });
    void queryClient.invalidateQueries({ queryKey: CONNECTIONS_QUERY_KEY });
  }

  return (
    <details>
      <summary className="cursor-pointer text-muted-foreground">
        Replace token for {connection.display_name}
      </summary>
      <form className="mt-2 space-y-2" onSubmit={(event) => void renew(event)} noValidate>
        <Field label={`New token for ${connection.display_name}`}>
          {(id) => (
            <Input
              id={id}
              type="password"
              autoComplete="off"
              value={token}
              onChange={(event) => {
                setToken(event.target.value);
              }}
            />
          )}
        </Field>
        {error === null ? null : <ErrorText>{error}</ErrorText>}
        {saved ? <p role="status">Token replaced.</p> : null}
        <Button type="submit" size="sm">
          Save new token
        </Button>
      </form>
    </details>
  );
}
