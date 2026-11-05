// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { type SyntheticEvent, useState } from "react";

import type { LimitInfo, PlatformSettings, WriteSettings } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { WRITE_SETTINGS_QUERY_KEY, useWriteSettings } from "@/api/queries";
import { platformLabel, words } from "@/actions/shared";
import { QueryFallback } from "@/components/states";
import { ErrorText, Field } from "@/components/form";
import { SwitchField } from "@/components/switch-field";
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
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatUtc } from "@/connections/shared";
import { SELECT_CLASS } from "@/projects/shared";

type Result = { data?: WriteSettings; error?: unknown };

/** Runs one settings change and keeps the cached settings in step; returns the error text or null. */
function useSettingsChange() {
  const queryClient = useQueryClient();
  return async (request: Promise<Result>, fallback: string): Promise<string | null> => {
    const { data, error } = await request;
    if (data === undefined) return errorMessage(error, fallback);
    queryClient.setQueryData(WRITE_SETTINGS_QUERY_KEY, data);
    return null;
  };
}

export const MASTER_OFF_TEXT =
  "When off, your agent can't suggest ad changes and MIA never changes your ad accounts.";
export const MASTER_ON_TEXT =
  "On. Your agent can suggest the changes you allow below. Nothing is sent until you approve it.";

/** "Ad account changes: On/Off" as a badge; the state is in the words, never in the colour alone. */
export function MasterSwitchBadge({ on }: { on: boolean }) {
  return <Badge variant={on ? "warning" : "muted"}>Ad account changes: {on ? "On" : "Off"}</Badge>;
}

/**
 * The write master switch (S-05; off by default). Turning it on asks first in a confirm dialog
 * (persona finding E-20); turning it off is immediate, because it is the kill switch.
 */
function MasterSwitch({ on }: { on: boolean }) {
  const client = useApi();
  const change = useSettingsChange();
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function apply(next: boolean) {
    setError(
      await change(
        client.PUT("/api/actions/settings/master-switch", { body: { on: next } }),
        "The master switch could not be changed.",
      ),
    );
  }
  return (
    <section
      aria-labelledby="master-switch-heading"
      className="space-y-3 rounded-lg border-2 border-border bg-card p-4"
    >
      <div className="flex flex-wrap items-center gap-3">
        <h2 id="master-switch-heading" className="text-lg font-semibold">
          Ad account changes
        </h2>
        <MasterSwitchBadge on={on} />
      </div>
      <SwitchField
        label="Write master switch: allow approved changes to ad accounts"
        checked={on}
        onCheckedChange={(next) => {
          if (next) setConfirming(true);
          else void apply(false);
        }}
        hint={on ? MASTER_ON_TEXT : MASTER_OFF_TEXT}
      />
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <AlertDialog open={confirming} onOpenChange={setConfirming}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Allow ad account changes?</AlertDialogTitle>
            <AlertDialogDescription>
              Your agent can then suggest the changes you allow on this page. Nothing reaches an ad
              account until you approve that change, and MIA checks it against these guardrails and
              the platform before sending it. You can turn this off at any time.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction onClick={() => void apply(true)}>Turn on</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}

function AccountLimit({
  connectionId,
  label,
  current,
}: {
  connectionId: string;
  label: string;
  current: { amount: string; currency: string } | null;
}) {
  const client = useApi();
  const change = useSettingsChange();
  const [amount, setAmount] = useState(current?.amount ?? "");
  const [currency, setCurrency] = useState(current?.currency ?? "USD");
  const [error, setError] = useState<string | null>(null);
  async function save(clear: boolean) {
    setError(
      await change(
        client.PUT("/api/actions/settings/account-limit", {
          body: {
            connection_id: connectionId,
            amount: clear ? null : amount.trim(),
            currency: clear ? null : currency.trim(),
          },
        }),
        "The account limit could not be saved.",
      ),
    );
  }
  return (
    <li className="space-y-2">
      <p className="text-sm">
        {label}:{" "}
        {current === null
          ? "no daily budget increase limit; budget increases are refused"
          : `daily budget increases up to ${current.amount} ${current.currency}`}
      </p>
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e: SyntheticEvent) => {
          e.preventDefault();
          void save(false);
        }}
      >
        <Field label={`Daily increase limit for ${label}`}>
          {(id) => (
            <Input
              id={id}
              inputMode="decimal"
              value={amount}
              onChange={(e) => {
                setAmount(e.target.value);
              }}
            />
          )}
        </Field>
        <Field label={`Currency for ${label}`}>
          {(id) => (
            <Input
              id={id}
              className="w-20"
              maxLength={3}
              value={currency}
              onChange={(e) => {
                setCurrency(e.target.value);
              }}
            />
          )}
        </Field>
        <Button type="submit" size="sm">
          Save limit
        </Button>
        {current === null ? null : (
          <Button type="button" size="sm" variant="outline" onClick={() => void save(true)}>
            Clear limit
          </Button>
        )}
      </form>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </li>
  );
}

/** "set_daily_budget" -> "Set daily budget". */
function sentence(name: string): string {
  const text = words(name);
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function Platform({ platform }: { platform: PlatformSettings }) {
  const client = useApi();
  const change = useSettingsChange();
  const [error, setError] = useState<string | null>(null);
  const name = platformLabel(platform.platform);
  async function toggle(actionType: string, enabled: boolean) {
    setError(
      await change(
        client.PUT("/api/actions/settings/enablement", {
          body: { platform: platform.platform, action_type: actionType, enabled },
        }),
        "The action type could not be changed.",
      ),
    );
  }
  // A platform with no connection has nothing to change; one with a type still on keeps its switches,
  // so it can be turned off.
  if (platform.accounts.length === 0 && !platform.actions.some((a) => a.enabled)) {
    return (
      <li className="flex flex-wrap items-center justify-between gap-2 rounded-lg border-2 border-border bg-card px-4 py-3 text-sm">
        <span>
          <span className="font-medium">{name}</span>: not connected.
        </span>
        <Link to="/connections" className="font-medium underline">
          Connect {name} to set its rules
        </Link>
      </li>
    );
  }
  return (
    <li>
      <fieldset className="space-y-3 rounded-lg border-2 border-border bg-card p-4">
        <legend className="px-1 font-semibold">Changes your agent may suggest for {name}</legend>
        <ul className="space-y-2" aria-label={`${name} action types`}>
          {platform.actions.map((action) => (
            <li key={action.action_type}>
              <SwitchField
                label={
                  <>
                    <span className="sr-only">{name}:</span> {sentence(action.action_type)}
                    {action.supported ? null : (
                      <span className="font-normal text-muted-foreground">
                        {" "}
                        (not supported in this version)
                      </span>
                    )}
                  </>
                }
                checked={action.enabled}
                disabled={!action.supported && !action.enabled}
                onCheckedChange={(next) => void toggle(action.action_type, next)}
                hint={action.description}
              />
            </li>
          ))}
        </ul>
        {error === null ? null : <ErrorText>{error}</ErrorText>}
        <details className="text-sm">
          <summary className="cursor-pointer font-medium">Built-in limits (always on)</summary>
          <ul className="mt-1 list-disc pl-5">
            {platform.constraints.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
        </details>
        {platform.accounts.length === 0 ? null : (
          <ul className="space-y-3" aria-label={`${name} accounts`}>
            {platform.accounts.map((account) => (
              <AccountLimit
                key={account.connection_id}
                connectionId={account.connection_id}
                label={account.display_name}
                current={account.daily_budget_increase_limit}
              />
            ))}
          </ul>
        )}
      </fieldset>
    </li>
  );
}

function LimitRow({ limit }: { limit: LimitInfo }) {
  const client = useApi();
  const change = useSettingsChange();
  const [value, setValue] = useState(String(limit.value));
  const [error, setError] = useState<string | null>(null);
  const label = `${words(limit.name)}${limit.percent ? " (%)" : ""}`;
  async function save() {
    const number = Number(value);
    if (!Number.isInteger(number)) {
      setError(`Enter a whole number from ${String(limit.min)} to ${String(limit.max)}.`);
      return;
    }
    setError(
      await change(
        client.PUT("/api/actions/settings/limits", { body: { name: limit.name, value: number } }),
        "The limit could not be saved.",
      ),
    );
  }
  return (
    <li>
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e: SyntheticEvent) => {
          e.preventDefault();
          void save();
        }}
      >
        <Field label={label} hint={`Default ${String(limit.default)}`}>
          {(id, hintId) => (
            <Input
              id={id}
              aria-describedby={hintId}
              className="w-28"
              inputMode="numeric"
              value={value}
              onChange={(e) => {
                setValue(e.target.value);
              }}
            />
          )}
        </Field>
        <Button type="submit" size="sm" aria-label={`Save ${label}`}>
          Save
        </Button>
      </form>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </li>
  );
}

function Ceilings({ settings }: { settings: WriteSettings }) {
  const client = useApi();
  const change = useSettingsChange();
  const accounts = settings.platforms.flatMap((p) =>
    p.accounts.map((a) => ({ ...a, platform: p.platform })),
  );
  const [connectionId, setConnectionId] = useState(accounts[0]?.connection_id ?? "");
  const [entity, setEntity] = useState("");
  const [amount, setAmount] = useState("");
  const [currency, setCurrency] = useState("USD");
  const [error, setError] = useState<string | null>(null);
  const nameOf = (id: string) => accounts.find((a) => a.connection_id === id)?.display_name ?? id;

  async function save(body: {
    connection_id: string;
    entity: string;
    amount: string | null;
    currency: string | null;
  }) {
    setError(
      await change(
        client.PUT("/api/actions/settings/budget-ceiling", { body }),
        "The ceiling could not be saved.",
      ),
    );
  }

  return (
    <section
      aria-labelledby="ceilings-heading"
      className="space-y-2 rounded-lg border-2 border-border bg-card p-4"
    >
      <h2 id="ceilings-heading" className="text-lg font-semibold">
        Daily budget ceilings
      </h2>
      <p className="text-sm text-muted-foreground">
        No budget increase is proposed for an entity until it has a ceiling here.
      </p>
      {settings.ceilings.length === 0 ? (
        <p className="text-sm">No ceiling yet.</p>
      ) : (
        <ul className="space-y-1 text-sm" aria-label="Budget ceilings">
          {settings.ceilings.map((c) => (
            <li
              key={`${c.connection_id}/${c.entity}`}
              className="flex flex-wrap items-center gap-2"
            >
              {nameOf(c.connection_id)} · <span className="font-mono">{c.entity}</span>: at most{" "}
              {c.amount} {c.currency} a day
              <Button
                size="sm"
                variant="outline"
                aria-label={`Remove the ceiling of ${c.entity}`}
                onClick={() =>
                  void save({
                    connection_id: c.connection_id,
                    entity: c.entity,
                    amount: null,
                    currency: null,
                  })
                }
              >
                Remove
              </Button>
            </li>
          ))}
        </ul>
      )}
      {accounts.length === 0 ? (
        <p className="text-sm text-muted-foreground">Connect an ad account to set a ceiling.</p>
      ) : (
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e: SyntheticEvent) => {
            e.preventDefault();
            void save({
              connection_id: connectionId,
              entity: entity.trim(),
              amount: amount.trim(),
              currency: currency.trim(),
            });
          }}
        >
          <Field label="Ad account">
            {(id) => (
              <select
                id={id}
                className={SELECT_CLASS}
                value={connectionId}
                onChange={(e) => {
                  setConnectionId(e.target.value);
                }}
              >
                {accounts.map((a) => (
                  <option key={a.connection_id} value={a.connection_id}>
                    {`${a.display_name} (${platformLabel(a.platform)})`}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Field label="Entity" hint="kind/id, e.g. campaign/123">
            {(id, hintId) => (
              <Input
                id={id}
                aria-describedby={hintId}
                value={entity}
                onChange={(e) => {
                  setEntity(e.target.value);
                }}
              />
            )}
          </Field>
          <Field label="Ceiling per day">
            {(id) => (
              <Input
                id={id}
                inputMode="decimal"
                value={amount}
                onChange={(e) => {
                  setAmount(e.target.value);
                }}
              />
            )}
          </Field>
          <Field label="Ceiling currency">
            {(id) => (
              <Input
                id={id}
                className="w-20"
                maxLength={3}
                value={currency}
                onChange={(e) => {
                  setCurrency(e.target.value);
                }}
              />
            )}
          </Field>
          <Button type="submit" size="sm">
            Save ceiling
          </Button>
        </form>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </section>
  );
}

/**
 * The Guardrails page at `/actions/guardrails` (P13.12): the write master switch with its confirm dialog,
 * the action types per connected platform, the limits, the budget ceilings, the account limits and the
 * recent changes to them. The rules themselves are enforced by the engine (S-05); this page only sets them.
 */
export function GuardrailsPage() {
  const settings = useWriteSettings();
  const data = settings.data;
  return (
    <section className="space-y-6">
      <header className="space-y-1">
        <h1 className="text-2xl font-semibold">Guardrails</h1>
        <p className="text-muted-foreground">
          What your agent may suggest for your ad accounts, and the limits every suggestion must
          stay within. Each change still waits for your approval in{" "}
          <Link to="/actions" className="font-medium text-foreground underline">
            Approvals
          </Link>
          .
        </p>
      </header>
      <QueryFallback query={settings} label="the write settings" shape="detail" />
      {data === undefined ? null : (
        <>
          <MasterSwitch on={data.master_switch} />
          <p className="text-sm">
            MIA asks for your password again before these changes: {data.reauthentication}.
          </p>
          <section aria-labelledby="platforms-heading" className="space-y-3">
            <h2 id="platforms-heading" className="text-lg font-semibold">
              Platforms
            </h2>
            <ul className="space-y-3" aria-label="Platforms">
              {data.platforms.map((p) => (
                <Platform key={p.platform} platform={p} />
              ))}
            </ul>
          </section>
          <section
            aria-labelledby="limits-heading"
            className="space-y-2 rounded-lg border-2 border-border bg-card p-4"
          >
            <h2 id="limits-heading" className="text-lg font-semibold">
              Limits per action and per day
            </h2>
            <ul className="space-y-2" aria-label="Limits">
              {data.limits.map((limit) => (
                <LimitRow key={limit.name} limit={limit} />
              ))}
            </ul>
          </section>
          <Ceilings settings={data} />
          <p className="text-sm text-muted-foreground">{data.notice}</p>
          <details className="text-sm">
            <summary className="cursor-pointer font-medium">
              Recent changes to these settings
            </summary>
            {data.events.length === 0 ? (
              <p className="mt-1">No change yet.</p>
            ) : (
              <ul className="mt-1 space-y-1" aria-label="Setting changes">
                {data.events.map((e, n) => (
                  <li key={`${e.at}-${String(n)}`}>
                    {formatUtc(e.at)} · {e.setting} = <code className="font-mono">{e.value}</code> ·{" "}
                    {e.actor}
                  </li>
                ))}
              </ul>
            )}
          </details>
        </>
      )}
    </section>
  );
}
