// SPDX-License-Identifier: AGPL-3.0-only

import { type SyntheticEvent, useId, useState } from "react";

import type { AppCreate, AppInfo, ProjectDetail } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { ErrorText, Field } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SELECT_CLASS, useProjectUpdate } from "@/projects/shared";

function storeKey(app: AppInfo): string {
  return app.platform === "ios" ? (app.bundle_id ?? "") : (app.package_name ?? "");
}

/**
 * A project's iOS and Android apps: the list and the add form (J-03). The Apps tab and the wizard's
 * step 5 use this same component.
 */
export function AppsEditor({
  detail,
  onChange,
}: {
  detail: ProjectDetail;
  onChange?: (detail: ProjectDetail) => void;
}) {
  const client = useApi();
  const update = useProjectUpdate(onChange);
  const [error, setError] = useState<string | null>(null);
  const projectId = detail.project.project_id;
  const apps = detail.project.apps;

  async function remove(app: AppInfo) {
    setError(null);
    const { data, error: failure } = await client.DELETE(
      "/api/projects/{project_id}/apps/{app_id}",
      { params: { path: { project_id: projectId, app_id: app.app_id } } },
    );
    if (data === undefined) {
      setError(errorMessage(failure, "The app could not be removed."));
      return;
    }
    update(data);
  }

  return (
    <div className="space-y-4">
      {apps.length === 0 ? (
        <p className="text-muted-foreground">No apps yet.</p>
      ) : (
        <ul className="divide-y divide-border rounded-md border border-border" aria-label="Apps">
          {apps.map((app) => (
            <li key={app.app_id} className="flex items-center justify-between gap-4 p-3">
              <div>
                <p className="font-medium">
                  {app.name} <span className="text-muted-foreground">· {platformLabel(app)}</span>
                </p>
                <p className="text-sm text-muted-foreground">
                  {storeKey(app)}
                  {app.apple_adam_id === null ? "" : ` · App Store ID ${app.apple_adam_id}`}
                  {app.connection_id === null ? "" : ` · through ${app.connection_id}`}
                </p>
              </div>
              <Button
                variant="outline"
                size="sm"
                aria-label={`Remove ${app.name} (${platformLabel(app)})`}
                onClick={() => void remove(app)}
              >
                Remove
              </Button>
            </li>
          ))}
        </ul>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <AddAppForm detail={detail} onAdded={update} />
    </div>
  );
}

function platformLabel(app: AppInfo): string {
  return app.platform === "ios" ? "iOS" : "Android";
}

function AddAppForm({
  detail,
  onAdded,
}: {
  detail: ProjectDetail;
  onAdded: (detail: ProjectDetail) => void;
}) {
  const client = useApi();
  const platformName = useId();
  const [platform, setPlatform] = useState<"ios" | "android">("ios");
  const [connection, setConnection] = useState("");
  const [name, setName] = useState(detail.project.name);
  const [key, setKey] = useState("");
  const [adamId, setAdamId] = useState("");
  const [error, setError] = useState<string | null>(null);
  const ios = platform === "ios";

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    if (name.trim() === "" || key.trim() === "") {
      setError(
        ios ? "Enter the app's name and bundle ID." : "Enter the app's name and package name.",
      );
      return;
    }
    const body: AppCreate = {
      platform,
      name: name.trim(),
      ...(ios ? { bundle_id: key.trim() } : { package_name: key.trim() }),
      ...(ios && adamId.trim() !== "" ? { apple_adam_id: adamId.trim() } : {}),
      ...(connection === "" ? {} : { connection_id: connection }),
    };
    const { data, error: failure } = await client.POST("/api/projects/{project_id}/apps", {
      params: { path: { project_id: detail.project.project_id } },
      body,
    });
    if (data === undefined) {
      setError(errorMessage(failure, "The app could not be added."));
      return;
    }
    setKey("");
    setAdamId("");
    onAdded(data);
  }

  return (
    <form
      className="space-y-3 rounded-md border border-border p-4"
      onSubmit={(event) => void submit(event)}
      noValidate
      aria-label="Add an app"
    >
      <h3 className="font-semibold">Add an app</h3>
      <fieldset className="space-y-1">
        <legend className="text-sm font-medium">Platform</legend>
        <div className="flex gap-4">
          {(["ios", "android"] as const).map((value) => (
            <label key={value} className="flex items-center gap-2 text-sm">
              <input
                type="radio"
                name={platformName}
                value={value}
                checked={platform === value}
                onChange={() => {
                  setPlatform(value);
                }}
              />
              {value === "ios" ? "iOS" : "Android"}
            </label>
          ))}
        </div>
      </fieldset>
      <Field
        label="Store connection"
        hint="Pick the app through a connected store account, or enter it by hand."
      >
        {(id, hintId) => (
          <select
            id={id}
            aria-describedby={hintId}
            className={SELECT_CLASS}
            value={connection}
            onChange={(event) => {
              setConnection(event.target.value);
            }}
          >
            <option value="">None: enter it by hand</option>
            {detail.connections.map((c) => (
              <option key={c.connection_id} value={c.connection_id}>
                {c.display_name} ({c.source})
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field label="App name">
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
      <Field label={ios ? "Bundle ID" : "Package name"} hint="For example: com.example.notes">
        {(id, hintId) => (
          <Input
            id={id}
            aria-describedby={hintId}
            autoComplete="off"
            spellCheck={false}
            value={key}
            onChange={(event) => {
              setKey(event.target.value);
            }}
          />
        )}
      </Field>
      {ios ? (
        <Field
          label="App Store ID"
          hint="The number in the App Store link (…/id1234567890). Needed when the app comes from a store connection."
        >
          {(id, hintId) => (
            <Input
              id={id}
              aria-describedby={hintId}
              inputMode="numeric"
              autoComplete="off"
              value={adamId}
              onChange={(event) => {
                setAdamId(event.target.value);
              }}
            />
          )}
        </Field>
      ) : null}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <Button type="submit">Add the app</Button>
    </form>
  );
}
