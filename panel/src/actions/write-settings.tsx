// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { type SyntheticEvent, useState } from "react";

import type { LimitInfo, PlatformSettings, WriteSettings } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { WRITE_SETTINGS_QUERY_KEY, useWriteSettings } from "@/api/queries";
import { platformLabel, words } from "@/actions/shared";
import { ErrorText, Field } from "@/components/form";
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

function MasterSwitch({ on }: { on: boolean }) {
  const client = useApi();
  const change = useSettingsChange();
  const [error, setError] = useState<string | null>(null);
  async function toggle(next: boolean) {
    setError(
      await change(
        client.PUT("/api/actions/settings/master-switch", { body: { on: next } }),
        "The master switch could not be changed.",
      ),
    );
  }
  return (
    <div className="space-y-1">
      <label className="flex items-center gap-2 font-medium">
        <input type="checkbox" checked={on} onChange={(e) => void toggle(e.target.checked)} />
        Write master switch: allow approved changes to ad accounts
      </label>
      <p className="text-sm text-muted-foreground">
        {on
          ? "On. Each platform and action type must still be enabled below, and every change needs your approval."
          : "Off (the default). No change is proposed or sent to any ad account."}
      </p>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </div>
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
  return (
    <fieldset className="space-y-2 rounded-md border border-border p-3">
      <legend className="px-1 font-semibold">{name}</legend>
      <ul className="space-y-1" aria-label={`${name} action types`}>
        {platform.actions.map((action) => (
          <li key={action.action_type}>
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={action.enabled}
                disabled={!action.supported && !action.enabled}
                onChange={(e) => void toggle(action.action_type, e.target.checked)}
              />
              {`${name}: ${words(action.action_type)}`}
              {action.supported ? null : (
                <span className="text-muted-foreground">(not supported in this version)</span>
              )}
            </label>
          </li>
        ))}
      </ul>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <details className="text-sm">
        <summary>Fixed platform rules</summary>
        <ul className="list-disc pl-5">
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
    <div className="space-y-2">
      <h3 className="font-semibold">Daily budget ceilings</h3>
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
              {nameOf(c.connection_id)} · {c.entity}: at most {c.amount} {c.currency} a day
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
    </div>
  );
}

/** The write guardrails: master switch, enablement, limits, ceilings, account limits and their changes. */
export function WriteSettingsSection() {
  const settings = useWriteSettings();
  const data = settings.data;
  return (
    <section
      className="space-y-4 rounded-md border border-border p-4"
      aria-labelledby="write-guardrails"
    >
      <h2 id="write-guardrails" className="text-xl font-semibold">
        Guardrails
      </h2>
      {settings.isError ? <ErrorText>{settings.error.message}</ErrorText> : null}
      {data === undefined ? null : (
        <>
          <MasterSwitch on={data.master_switch} />
          <p className="text-sm">Re-authentication is asked for: {data.reauthentication}.</p>
          <div className="space-y-3">
            {data.platforms.map((p) => (
              <Platform key={p.platform} platform={p} />
            ))}
          </div>
          <div className="space-y-2">
            <h3 className="font-semibold">Limits per action and per day</h3>
            <ul className="space-y-2" aria-label="Limits">
              {data.limits.map((limit) => (
                <LimitRow key={limit.name} limit={limit} />
              ))}
            </ul>
          </div>
          <Ceilings settings={data} />
          <p className="text-sm text-muted-foreground">{data.notice}</p>
          <details className="text-sm">
            <summary>Recent changes to these settings</summary>
            {data.events.length === 0 ? (
              <p>No change yet.</p>
            ) : (
              <ul className="space-y-1" aria-label="Setting changes">
                {data.events.map((e, n) => (
                  <li key={`${e.at}-${String(n)}`}>
                    {formatUtc(e.at)} · {e.setting} = <code>{e.value}</code> · {e.actor}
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
