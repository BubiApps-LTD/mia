// SPDX-License-Identifier: AGPL-3.0-only

import { PencilIcon, PlusIcon, SmartphoneIcon, TabletSmartphoneIcon } from "lucide-react";
import { type SyntheticEvent, useId, useState } from "react";

import type { AppCreate, AppInfo, AppUpdate, ConnectionInfo, ProjectDetail } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { ErrorText, Field } from "@/components/form";
import { EmptyState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { AppIcon } from "@/projects/app-icon";
import { platformLabel } from "@/projects/overview-state";
import { SELECT_CLASS, useProjectUpdate } from "@/projects/shared";
import { parseStoreLink } from "@/projects/store-link";
import { cn } from "@/lib/utils";

type Platform = AppInfo["platform"];

/** The store source an app of each platform can be picked through (U-20: only store connections). */
const STORE_SOURCE: Record<Platform, string> = {
  ios: "app_store_connect",
  android: "google_play",
};

const PLATFORM_CARDS: readonly {
  value: Platform;
  title: string;
  detail: string;
  store: string;
  icon: typeof SmartphoneIcon;
}[] = [
  {
    value: "ios",
    title: "iOS",
    detail: "App Store: iPhone and iPad",
    store: "App Store",
    icon: TabletSmartphoneIcon,
  },
  {
    value: "android",
    title: "Android",
    detail: "Google Play",
    store: "Google Play",
    icon: SmartphoneIcon,
  },
];

/** A bare App Store ID typed into the store field (the number of an App Store link). */
const APP_STORE_ID = /^[1-9][0-9]{0,19}$/;

function storeKey(app: AppInfo): string {
  return app.platform === "ios" ? (app.bundle_id ?? "") : (app.package_name ?? "");
}

type Editing = { mode: "add" } | { mode: "edit"; app: AppInfo };

/**
 * A project's iOS and Android apps (J-03, P13.09): one row per app (icon or monogram, name, platform,
 * bundle ID or package name) with Edit and Remove, and "Add app", which opens the app dialog. The Apps
 * tab and the wizard's first-project step use this same component.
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
  const [editing, setEditing] = useState<Editing | null>(null);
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
        <EmptyState
          compact
          title="No apps yet"
          ask="Ask your agent to find this project's apps in your store accounts and add them."
          steps={["Or add one yourself with Add app below."]}
        >
          Add the iOS and Android apps of this project so its data can be matched to them.
        </EmptyState>
      ) : (
        <ul className="divide-y divide-border rounded-md border border-border" aria-label="Apps">
          {apps.map((app) => (
            <li key={app.app_id} className="flex flex-wrap items-center gap-3 p-3">
              <AppIcon projectId={projectId} app={app} />
              <div className="min-w-0 flex-1">
                <p className="flex flex-wrap items-center gap-2 font-medium">
                  {app.name}
                  <Badge variant="outline">{platformLabel(app.platform)}</Badge>
                </p>
                <p className="text-sm text-muted-foreground">
                  <span className="font-mono">{storeKey(app)}</span>
                  {app.apple_adam_id === null ? "" : ` · App Store ID ${app.apple_adam_id}`}
                  {app.connection_id === null
                    ? ""
                    : ` · from ${connectionName(detail.connections, app.connection_id)}`}
                </p>
              </div>
              <div className="flex gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  aria-label={`Edit ${app.name} (${platformLabel(app.platform)})`}
                  onClick={() => {
                    setEditing({ mode: "edit", app });
                  }}
                >
                  <PencilIcon aria-hidden="true" />
                  Edit
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  aria-label={`Remove ${app.name} (${platformLabel(app.platform)})`}
                  onClick={() => void remove(app)}
                >
                  Remove
                </Button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <Button
        variant={apps.length === 0 ? "default" : "outline"}
        onClick={() => {
          setEditing({ mode: "add" });
        }}
      >
        <PlusIcon aria-hidden="true" />
        Add app
      </Button>
      <Dialog
        open={editing !== null}
        onOpenChange={(open) => {
          if (!open) setEditing(null);
        }}
      >
        {editing === null ? null : (
          <DialogContent className="max-h-[90vh] overflow-y-auto">
            <AppForm
              key={editing.mode === "edit" ? editing.app.app_id : "add"}
              detail={detail}
              app={editing.mode === "edit" ? editing.app : null}
              onSaved={(next) => {
                update(next);
                setEditing(null);
              }}
            />
          </DialogContent>
        )}
      </Dialog>
    </div>
  );
}

function connectionName(connections: ConnectionInfo[], id: string): string {
  return connections.find((c) => c.connection_id === id)?.display_name ?? id;
}

/** What a pasted store link filled in, or why it could not be read. */
type LinkNote = { ok: boolean; text: string } | null;

/**
 * The add/edit app dialog's form. Adding: platform cards, an optional store connection (App Store
 * Connect for iOS, Google Play for Android; hidden while none exists), one "Store link or App Store ID"
 * field that fills the IDs (P13.22, V-31), the name and the bundle ID or package name. Editing shows the
 * platform as a read-only chip, keeps the connection (remove and add the app to change them) and sends
 * only the changed fields.
 */
function AppForm({
  detail,
  app,
  onSaved,
}: {
  detail: ProjectDetail;
  app: AppInfo | null;
  onSaved: (detail: ProjectDetail) => void;
}) {
  const client = useApi();
  const platformName = useId();
  const [platform, setPlatform] = useState<Platform>(app?.platform ?? "ios");
  const [connection, setConnection] = useState(app?.connection_id ?? "");
  const [name, setName] = useState(app?.name ?? "");
  const [key, setKey] = useState(app === null ? "" : storeKey(app));
  const [adamId, setAdamId] = useState(app?.apple_adam_id ?? "");
  // the store field: a store link, or for iOS the App Store ID itself
  const [link, setLink] = useState(app?.apple_adam_id ?? "");
  const [linkNote, setLinkNote] = useState<LinkNote>(null);
  const [error, setError] = useState<string | null>(null);
  const ios = platform === "ios";
  const editing = app !== null;
  const stores = detail.connections.filter((c) => c.source === STORE_SOURCE[platform]);
  const adamRequired = ios && connection !== "";

  function choosePlatform(value: Platform) {
    setPlatform(value);
    if (value !== platform) {
      setConnection("");
      setKey("");
      setAdamId("");
    }
  }

  function readLink(text: string) {
    setLink(text);
    if (text.trim() === "") {
      setLinkNote(null);
      if (platform === "ios") setAdamId("");
      return;
    }
    const number = text.trim();
    if (APP_STORE_ID.test(number)) {
      if (editing && platform !== "ios") {
        setLinkNote({
          ok: false,
          text: `An App Store ID is for iOS; this app is ${platformLabel(platform)}.`,
        });
        return;
      }
      if (!editing) choosePlatform("ios");
      setAdamId(number);
      setLinkNote(null);
      return;
    }
    const parsed = parseStoreLink(text);
    if (parsed === null) {
      setLinkNote({
        ok: false,
        text: ios
          ? "This is not an App Store or Google Play app link, or an App Store ID."
          : "This is not an App Store or Google Play app link.",
      });
      return;
    }
    if (editing && parsed.platform !== platform) {
      setLinkNote({
        ok: false,
        text: `This link is for ${platformLabel(parsed.platform)}; this app is ${platformLabel(platform)}.`,
      });
      return;
    }
    if (parsed.platform === "ios") {
      if (!editing) choosePlatform("ios");
      setAdamId(parsed.appleAdamId);
      setLinkNote({
        ok: true,
        text: `Filled in the App Store ID ${parsed.appleAdamId}. Enter the bundle ID: it is not in the link.`,
      });
    } else {
      if (!editing) choosePlatform("android");
      setKey(parsed.packageName);
      setLinkNote({ ok: true, text: `Filled in the package name ${parsed.packageName}.` });
    }
  }

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    setError(null);
    if (name.trim() === "" || key.trim() === "") {
      setError(
        ios ? "Enter the app's name and bundle ID." : "Enter the app's name and package name.",
      );
      return;
    }
    if (linkNote !== null && !linkNote.ok) {
      setError(linkNote.text);
      return;
    }
    if (adamRequired && adamId.trim() === "") {
      setError("Enter the store link or the App Store ID: an app from App Store Connect needs it.");
      return;
    }
    const result = editing ? await save(app) : await add();
    if (result.data === undefined) {
      setError(
        errorMessage(
          result.error,
          editing ? "The app could not be saved." : "The app could not be added.",
        ),
      );
      return;
    }
    onSaved(result.data);
  }

  function add() {
    const body: AppCreate = {
      platform,
      name: name.trim(),
      ...(ios ? { bundle_id: key.trim() } : { package_name: key.trim() }),
      ...(ios && adamId.trim() !== "" ? { apple_adam_id: adamId.trim() } : {}),
      ...(connection === "" ? {} : { connection_id: connection }),
    };
    return client.POST("/api/projects/{project_id}/apps", {
      params: { path: { project_id: detail.project.project_id } },
      body,
    });
  }

  function save(current: AppInfo) {
    const body: AppUpdate = {};
    if (name.trim() !== current.name) body.name = name.trim();
    if (key.trim() !== storeKey(current)) body.store_key = key.trim();
    if (ios && adamId.trim() !== (current.apple_adam_id ?? "")) {
      body.apple_adam_id = adamId.trim() === "" ? null : adamId.trim();
    }
    return client.PATCH("/api/projects/{project_id}/apps/{app_id}", {
      params: { path: { project_id: detail.project.project_id, app_id: current.app_id } },
      body,
    });
  }

  return (
    <form
      className="space-y-4"
      onSubmit={(event) => void submit(event)}
      noValidate
      aria-label={editing ? "Edit app" : "Add app"}
    >
      <DialogHeader>
        <DialogTitle>{editing ? `Edit ${app.name}` : "Add app"}</DialogTitle>
        <DialogDescription>
          {editing
            ? "Change the app's name or its store IDs."
            : "Paste its App Store or Google Play link, or enter the details yourself."}
        </DialogDescription>
      </DialogHeader>
      {editing ? (
        <div className="space-y-1" data-platform-chip="">
          <p className="text-sm font-medium">Platform</p>
          <PlatformChip platform={platform} />
          <p className="text-sm text-muted-foreground">
            To change the platform or the store account, remove this app and add it again.
          </p>
        </div>
      ) : (
        <fieldset className="space-y-2">
          <legend className="text-sm font-medium">Platform</legend>
          <div className="grid grid-cols-2 gap-3">
            {PLATFORM_CARDS.map(({ value, title, detail: line, icon: Icon }) => (
              <label
                key={value}
                className={cn(
                  "flex cursor-pointer items-start gap-3 rounded-lg border-2 border-input bg-card p-3 has-checked:border-foreground has-focus-visible:ring-2 has-focus-visible:ring-ring",
                )}
              >
                <input
                  type="radio"
                  name={platformName}
                  value={value}
                  className="sr-only"
                  checked={platform === value}
                  onChange={() => {
                    choosePlatform(value);
                  }}
                />
                <Icon className="mt-0.5 size-5 shrink-0" aria-hidden="true" />
                <span>
                  <span className="block font-medium">{title}</span>
                  <span className="block text-sm text-muted-foreground">{line}</span>
                </span>
              </label>
            ))}
          </div>
        </fieldset>
      )}
      <div className="space-y-1">
        <Field
          label={
            ios
              ? adamRequired
                ? "Store link or App Store ID"
                : "Store link or App Store ID (optional)"
              : "Store link (optional)"
          }
          hint={
            ios
              ? "For example: https://apps.apple.com/app/id1234567890 or 1234567890. Lets MIA match store data to this app."
              : "For example: https://play.google.com/store/apps/details?id=com.example.notes"
          }
        >
          {(id, hintId) => (
            <Input
              id={id}
              aria-describedby={hintId}
              type="text"
              autoComplete="off"
              spellCheck={false}
              value={link}
              onChange={(event) => {
                readLink(event.target.value);
              }}
            />
          )}
        </Field>
        {linkNote === null ? null : (
          <p
            role="status"
            className={cn(
              "text-sm",
              linkNote.ok ? "text-foreground" : "font-medium text-destructive",
            )}
          >
            {linkNote.text}
          </p>
        )}
      </div>
      {editing ? (
        app.connection_id === null ? null : (
          <p className="text-sm">
            Store account: {connectionName(detail.connections, app.connection_id)}
          </p>
        )
      ) : stores.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          Once you connect {ios ? "App Store Connect" : "Google Play"}, MIA can match its store data
          to this app.
        </p>
      ) : (
        <Field
          label="Store account"
          hint={`Pick the ${ios ? "App Store Connect" : "Google Play"} account the app is in, so its store data reaches this project.`}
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
              <option value="">No store account: enter details manually</option>
              {stores.map((c) => (
                <option key={c.connection_id} value={c.connection_id}>
                  {c.display_name}
                </option>
              ))}
            </select>
          )}
        </Field>
      )}
      <Field label="App name">
        {(id) => (
          <Input
            id={id}
            value={name}
            autoComplete="off"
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
            className="font-mono"
            autoComplete="off"
            spellCheck={false}
            value={key}
            onChange={(event) => {
              setKey(event.target.value);
            }}
          />
        )}
      </Field>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <DialogFooter>
        <Button type="submit">{editing ? "Save" : "Add app"}</Button>
      </DialogFooter>
    </form>
  );
}

/** The read-only platform of an app being edited (V-31): "iOS · App Store", "Android · Google Play". */
function PlatformChip({ platform }: { platform: Platform }) {
  const card = PLATFORM_CARDS.find((c) => c.value === platform);
  if (card === undefined) return null;
  const Icon = card.icon;
  return (
    <Badge variant="outline" className="gap-1.5 py-1">
      <Icon aria-hidden="true" className="size-4" />
      {card.title} · {card.store}
    </Badge>
  );
}
