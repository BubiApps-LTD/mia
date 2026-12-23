// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { type SyntheticEvent, useId, useState } from "react";

import type { AccountInfo, LimitInfo, PlatformSettings, WriteSettings } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { WRITE_SETTINGS_QUERY_KEY, useWriteSettings } from "@/api/queries";
import {
  actionHint,
  actionLabel,
  constraintText,
  platformLabel,
  UNDO_NOTICE,
  words,
} from "@/actions/shared";
import { accountLabel } from "@/lib/ad-account";
import { EmptyState, QueryFallback } from "@/components/states";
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
import { SELECT_CLASS } from "@/projects/shared";
import { LocalTime } from "@/components/local-time";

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

/**
 * "On"/"Off" as a badge; the state is in the words, never in the colour alone. Next to the "Ad account
 * changes" heading it says only On or Off (R-07); elsewhere `named` adds what is on.
 */
export function MasterSwitchBadge({ on, named = false }: { on: boolean; named?: boolean }) {
  const state = on ? "On" : "Off";
  return (
    <Badge variant={on ? "warning" : "muted"}>
      {named ? `Ad account changes: ${state}` : state}
    </Badge>
  );
}

/** "Saved." after a change went through: the one save indicator every card uses (R-19). */
function SavedNote({ text = "Saved." }: { text?: string }) {
  return (
    <p role="status" className="text-sm text-muted-foreground">
      {text}
    </p>
  );
}

/** The account in the panel's words: "Snap Notes Ads (123-456-7890)" (R-08). */
function accountName(platform: string, account: AccountInfo): string {
  return accountLabel({
    source: platform,
    id: account.account_id,
    name: account.account_name,
    fallback: account.display_name,
  });
}

/**
 * The write master switch (S-05; off by default). Turning it on asks first in a confirm dialog
 * (persona finding E-20); turning it off is immediate, because it is the kill switch.
 */
function MasterSwitch({ on, reauthentication }: { on: boolean; reauthentication: string }) {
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
      className="space-y-3 rounded-lg border border-border bg-card p-4"
    >
      <div className="flex flex-wrap items-center gap-3">
        <h2 id="master-switch-heading" className="text-lg font-semibold">
          Ad account changes
        </h2>
        <MasterSwitchBadge on={on} />
      </div>
      <SwitchField
        label="Allow ad account changes"
        checked={on}
        onCheckedChange={(next) => {
          if (next) setConfirming(true);
          else void apply(false);
        }}
        hint={on ? MASTER_ON_TEXT : MASTER_OFF_TEXT}
      />
      <p className="text-sm text-muted-foreground">
        MIA asks for your password again before these changes: {reauthentication}.
      </p>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      <AlertDialog open={confirming} onOpenChange={setConfirming}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Allow ad account changes?</AlertDialogTitle>
            <AlertDialogDescription>
              Your agent can suggest ad changes within these limits. Nothing is sent until you
              approve it in Approvals. You can turn this off any time.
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

function AccountLimit({ platform, account }: { platform: string; account: AccountInfo }) {
  const client = useApi();
  const change = useSettingsChange();
  const current = account.daily_budget_increase_limit;
  const label = accountName(platform, account);
  const [amount, setAmount] = useState(current?.amount ?? "");
  const [currency, setCurrency] = useState(current?.currency ?? "USD");
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  async function save(clear: boolean) {
    setSaved(false);
    const failure = await change(
      client.PUT("/api/actions/settings/account-limit", {
        body: {
          connection_id: account.connection_id,
          amount: clear ? null : amount.trim(),
          currency: clear ? null : currency.trim(),
        },
      }),
      "The account limit could not be saved.",
    );
    setError(failure);
    setSaved(failure === null);
    if (clear && failure === null) setAmount("");
  }
  return (
    <li className="space-y-2">
      <p className="text-sm">
        Daily budget increase limit for {label}:{" "}
        {current === null
          ? "not set. Your agent can't suggest budget increases until you set one."
          : `up to ${current.amount} ${current.currency} a day in total.`}
      </p>
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e: SyntheticEvent) => {
          e.preventDefault();
          void save(false);
        }}
      >
        {/* the sentence above names the account; the labels only name the field (P13.32) */}
        <Field label="Amount per day" hiddenLabel={`for ${label}`}>
          {(id) => (
            <Input
              id={id}
              inputMode="decimal"
              value={amount}
              onChange={(e) => {
                setSaved(false);
                setAmount(e.target.value);
              }}
            />
          )}
        </Field>
        <Field label="Currency" hiddenLabel={`for ${label}`}>
          {(id) => (
            <Input
              id={id}
              className="w-20"
              maxLength={3}
              value={currency}
              onChange={(e) => {
                setSaved(false);
                setCurrency(e.target.value);
              }}
            />
          )}
        </Field>
        {/* the buttons are as tall as the inputs, so their edges line up (P13.32) */}
        <Button type="submit">Save limit</Button>
        {current === null ? null : (
          <Button type="button" variant="outline" onClick={() => void save(true)}>
            Clear limit
          </Button>
        )}
      </form>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      {saved && error === null ? <SavedNote /> : null}
    </li>
  );
}

/** The daily budget increase limit of every connected ad account, one card (R-07, R-19). */
function AccountLimits({ platforms }: { platforms: PlatformSettings[] }) {
  const accounts = platforms.flatMap((p) => p.accounts.map((a) => ({ platform: p.platform, a })));
  if (accounts.length === 0) return null;
  return (
    <section
      aria-labelledby="account-limits-heading"
      className="space-y-3 rounded-lg border border-border bg-card p-4"
    >
      <h2 id="account-limits-heading" className="text-lg font-semibold">
        Daily budget increase limit per account
      </h2>
      <p className="text-sm text-muted-foreground">
        The most that all budget increases in one account may add together in one day.
      </p>
      <ul className="space-y-4" aria-label="Account limits">
        {accounts.map(({ platform, a }) => (
          <AccountLimit key={a.connection_id} platform={platform} account={a} />
        ))}
      </ul>
    </section>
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
  const [saved, setSaved] = useState(false);
  const name = platformLabel(platform.platform);
  async function toggle(actionType: string, enabled: boolean) {
    setSaved(false);
    const failure = await change(
      client.PUT("/api/actions/settings/enablement", {
        body: { platform: platform.platform, action_type: actionType, enabled },
      }),
      "The action type could not be changed.",
    );
    setError(failure);
    setSaved(failure === null);
  }
  // A platform with no connection has nothing to change; one with a type still on keeps its switches,
  // so it can be turned off.
  if (platform.accounts.length === 0 && !platform.actions.some((a) => a.enabled)) {
    return (
      <li className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-card px-4 py-3 text-sm">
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
      <fieldset className="space-y-3 rounded-lg border border-border bg-card p-4">
        <legend className="sr-only">Changes your agent may suggest for {name}</legend>
        <h3 aria-hidden="true" className="font-semibold">
          Changes your agent may suggest for {name}
        </h3>
        <p className="text-sm text-muted-foreground">Each switch saves as soon as you flip it.</p>
        <ul className="space-y-2" aria-label={`${name} action types`}>
          {platform.actions.map((action) => (
            <li key={action.action_type}>
              <SwitchField
                label={
                  <>
                    <span className="sr-only">{name}:</span> {actionLabel(action.action_type)}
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
                hint={actionHint(action.action_type, action.description)}
              />
            </li>
          ))}
        </ul>
        {error === null ? null : <ErrorText>{error}</ErrorText>}
        {saved && error === null ? <SavedNote /> : null}
        <details className="text-sm">
          <summary className="cursor-pointer font-medium">Built-in limits (always on)</summary>
          <ul className="mt-1 list-disc pl-5">
            {platform.constraints.map((c) => (
              <li key={c}>{constraintText(c)}</li>
            ))}
          </ul>
        </details>
      </fieldset>
    </li>
  );
}

/** Each limit as a labelled field with its unit (V-15). An unknown limit falls back to its words. */
const LIMIT_LABELS: Record<string, string> = {
  budget_increase_per_action: "Max budget increase per change",
  budget_decrease_per_action: "Max budget decrease per change",
  bid_target_change_per_action: "Max bid target change",
  countries_added_per_action: "Max countries added per change",
  keywords_added_per_action: "Max keywords added per change",
  actions_applied_per_day: "Max changes per day",
};

function limitLabel(limit: LimitInfo): string {
  const name = LIMIT_LABELS[limit.name] ?? sentence(limit.name);
  return limit.percent ? `${name} (%)` : name;
}

/** All limits in one form with one "Save limits" (V-15): only the changed values are sent. */
function LimitsForm({ limits }: { limits: LimitInfo[] }) {
  const client = useApi();
  const change = useSettingsChange();
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(limits.map((l) => [l.name, String(l.value)])),
  );
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  async function save() {
    setError(null);
    setSaved(false);
    const changed = limits.filter((l) => (values[l.name] ?? "").trim() !== String(l.value));
    for (const limit of changed) {
      const number = Number((values[limit.name] ?? "").trim());
      if (!Number.isInteger(number) || number < limit.min || number > limit.max) {
        setError(
          `${limitLabel(limit)}: enter a whole number from ${String(limit.min)} to ${String(limit.max)}.`,
        );
        return;
      }
    }
    for (const limit of changed) {
      const failure = await change(
        client.PUT("/api/actions/settings/limits", {
          body: { name: limit.name, value: Number((values[limit.name] ?? "").trim()) },
        }),
        "The limits could not be saved.",
      );
      if (failure !== null) {
        setError(failure);
        return;
      }
    }
    setSaved(true);
  }
  return (
    <form
      className="space-y-3"
      onSubmit={(e: SyntheticEvent) => {
        e.preventDefault();
        void save();
      }}
    >
      <ul className="space-y-2" aria-label="Limits">
        {limits.map((limit) => (
          <li key={limit.name}>
            <Field label={limitLabel(limit)} hint={`Default ${String(limit.default)}`}>
              {(id, hintId) => (
                <div className="flex items-center gap-2">
                  <Input
                    id={id}
                    aria-describedby={hintId}
                    className="w-28"
                    inputMode="numeric"
                    value={values[limit.name] ?? ""}
                    onChange={(e) => {
                      const next = e.target.value;
                      setValues((current) => ({ ...current, [limit.name]: next }));
                    }}
                  />
                  {limit.percent ? (
                    <span className="text-sm text-muted-foreground" aria-hidden="true">
                      %
                    </span>
                  ) : null}
                </div>
              )}
            </Field>
          </li>
        ))}
      </ul>
      <Button type="submit">Save limits</Button>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      {saved && error === null ? <p role="status">Limits saved.</p> : null}
    </form>
  );
}

/**
 * A ceiling's entity in words: the synced campaign's name, else "Campaign 123". `campaigns` is the ceiling's
 * own connection's campaigns, as two platforms can share a campaign ID (P13.29).
 */
function entityName(entity: string, campaigns: Map<string, string | null> | undefined): string {
  const slash = entity.indexOf("/");
  if (slash < 0) return entity;
  const kind = entity.slice(0, slash);
  const id = entity.slice(slash + 1);
  const name = kind === "campaign" ? campaigns?.get(id) : undefined;
  if (name !== undefined && name !== null) return name;
  return `${ENTITY_WORDS[kind] ?? sentence(kind)} ${id}`;
}

const ENTITY_WORDS: Record<string, string> = {
  campaign: "Campaign",
  adset: "Ad set",
  adgroup: "Ad group",
};

/** The entity kinds a daily budget change targets on `platform` (Meta ad sets, TikTok ad groups too). */
function budgetKinds(settings: WriteSettings, platform: string | undefined): string[] {
  const kinds = settings.platforms
    .find((p) => p.platform === platform)
    ?.actions.find((a) => a.action_type === "set_daily_budget")?.entity_kinds;
  return kinds !== undefined && kinds.length > 0 ? kinds : ["campaign"];
}

/**
 * Daily budget ceilings (R-08): the account as "Snap Notes Ads (123-456-7890)" and a campaign picker fed by
 * the account's synced campaigns; before the first sync it says when they appear. Where a budget sits on an
 * ad set or ad group (Meta ad set budgets, TikTok with CBO off), "Applies to" picks that level and its ID
 * is typed, as no ad set list is synced (P13 review r1).
 */
function Ceilings({ settings }: { settings: WriteSettings }) {
  const client = useApi();
  const change = useSettingsChange();
  const accounts = settings.platforms.flatMap((p) =>
    p.accounts.map((a) => ({ ...a, platform: p.platform, label: accountName(p.platform, a) })),
  );
  const [connectionId, setConnectionId] = useState(accounts[0]?.connection_id ?? "");
  const selected = accounts.find((a) => a.connection_id === connectionId) ?? accounts[0];
  const campaigns = selected?.campaigns ?? [];
  const kinds = budgetKinds(settings, selected?.platform);
  const [kindChoice, setKind] = useState("campaign");
  const kind = kinds.includes(kindChoice) ? kindChoice : (kinds[0] ?? "campaign");
  const kindWord = ENTITY_WORDS[kind] ?? sentence(kind);
  // no campaign to pick yet: the inputs wait too and say why (P13.32)
  const waiting = kind === "campaign" && campaigns.length === 0;
  const waitingId = useId();
  const [campaign, setCampaign] = useState("");
  const [entityId, setEntityId] = useState("");
  const [amount, setAmount] = useState("");
  const [currency, setCurrency] = useState("USD");
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const nameOf = (id: string) => accounts.find((a) => a.connection_id === id)?.label ?? id;
  const campaignNames = new Map(
    accounts.map(
      (a) => [a.connection_id, new Map(a.campaigns.map((c) => [c.campaign_id, c.name]))] as const,
    ),
  );

  async function save(
    body: { connection_id: string; entity: string; amount: string | null; currency: string | null },
    done: string,
  ) {
    setSaved(null);
    const failure = await change(
      client.PUT("/api/actions/settings/budget-ceiling", { body }),
      "The ceiling could not be saved.",
    );
    setError(failure);
    if (failure === null) setSaved(done);
  }

  return (
    <section
      aria-labelledby="ceilings-heading"
      className="space-y-2 rounded-lg border border-border bg-card p-4"
    >
      <h2 id="ceilings-heading" className="text-lg font-semibold">
        Daily budget ceilings
      </h2>
      <p className="text-sm text-muted-foreground">
        Set a daily budget ceiling per campaign. Your agent can&apos;t suggest a budget increase for
        a campaign without one.
      </p>
      {settings.ceilings.length === 0 ? (
        <EmptyState
          compact
          title="No ceiling yet"
          ask="Ask your agent to list your campaigns' daily budgets so you can pick the ceilings."
          steps={["Then set a ceiling per campaign with the form below."]}
        />
      ) : (
        <ul className="space-y-1 text-sm" aria-label="Budget ceilings">
          {settings.ceilings.map((c) => {
            const what = entityName(c.entity, campaignNames.get(c.connection_id));
            return (
              <li
                key={`${c.connection_id}/${c.entity}`}
                className="flex flex-wrap items-center gap-2"
              >
                {what} in {nameOf(c.connection_id)}: at most {c.amount} {c.currency} a day
                <Button
                  size="sm"
                  variant="outline"
                  aria-label={`Remove ceiling for ${what}`}
                  onClick={() =>
                    void save(
                      {
                        connection_id: c.connection_id,
                        entity: c.entity,
                        amount: null,
                        currency: null,
                      },
                      "Ceiling removed.",
                    )
                  }
                >
                  Remove
                </Button>
              </li>
            );
          })}
        </ul>
      )}
      {selected === undefined ? (
        <p className="text-sm text-muted-foreground">Connect an ad account to set a ceiling.</p>
      ) : (
        <form
          className="flex flex-wrap items-start gap-2"
          onSubmit={(e: SyntheticEvent) => {
            e.preventDefault();
            const id = kind === "campaign" ? campaign : entityId.trim();
            if (id === "") {
              setSaved(null);
              setError(
                kind === "campaign"
                  ? "Choose a campaign."
                  : `Enter the ${kindWord.toLowerCase()} ID.`,
              );
              return;
            }
            void save(
              {
                connection_id: selected.connection_id,
                entity: `${kind}/${id}`,
                amount: amount.trim(),
                currency: currency.trim(),
              },
              "Ceiling saved.",
            );
          }}
        >
          <Field label="Ad account">
            {(id) => (
              <select
                id={id}
                className={SELECT_CLASS}
                value={selected.connection_id}
                onChange={(e) => {
                  setConnectionId(e.target.value);
                  setCampaign("");
                  setEntityId("");
                  setSaved(null);
                }}
              >
                {accounts.map((a) => (
                  <option key={a.connection_id} value={a.connection_id}>
                    {a.label}
                  </option>
                ))}
              </select>
            )}
          </Field>
          {kinds.length > 1 ? (
            <Field label="Applies to">
              {(id) => (
                <select
                  id={id}
                  className={SELECT_CLASS}
                  value={kind}
                  onChange={(e) => {
                    setKind(e.target.value);
                    setEntityId("");
                    setSaved(null);
                  }}
                >
                  {kinds.map((k) => (
                    <option key={k} value={k}>
                      {ENTITY_WORDS[k] ?? sentence(k)}
                    </option>
                  ))}
                </select>
              )}
            </Field>
          ) : null}
          {kind !== "campaign" ? (
            <Field label={`${kindWord} ID`}>
              {(id) => (
                <Input
                  id={id}
                  value={entityId}
                  onChange={(e) => {
                    setSaved(null);
                    setEntityId(e.target.value);
                  }}
                />
              )}
            </Field>
          ) : waiting ? (
            <p id={waitingId} className="mt-6 max-w-xs text-sm text-muted-foreground">
              Campaigns appear here after {platformLabel(selected.platform)} syncs.
            </p>
          ) : (
            <Field label="Campaign">
              {(id) => (
                <select
                  id={id}
                  className={SELECT_CLASS}
                  value={campaign}
                  onChange={(e) => {
                    setCampaign(e.target.value);
                    setSaved(null);
                  }}
                >
                  <option value="">Choose a campaign</option>
                  {campaigns.map((c) => (
                    <option key={c.campaign_id} value={c.campaign_id}>
                      {c.name ?? `Campaign ${c.campaign_id}`}
                    </option>
                  ))}
                </select>
              )}
            </Field>
          )}
          <Field label="Ceiling per day">
            {(id) => (
              <Input
                id={id}
                disabled={waiting}
                aria-describedby={waiting ? waitingId : undefined}
                inputMode="decimal"
                value={amount}
                onChange={(e) => {
                  setSaved(null);
                  setAmount(e.target.value);
                }}
              />
            )}
          </Field>
          <Field label="Ceiling currency">
            {(id) => (
              <Input
                id={id}
                disabled={waiting}
                aria-describedby={waiting ? waitingId : undefined}
                className="w-20"
                maxLength={3}
                value={currency}
                onChange={(e) => {
                  setSaved(null);
                  setCurrency(e.target.value);
                }}
              />
            )}
          </Field>
          <Button
            type="submit"
            className="mt-6"
            disabled={waiting}
            aria-describedby={waiting ? waitingId : undefined}
          >
            Save ceiling
          </Button>
        </form>
      )}
      {error === null ? null : <ErrorText>{error}</ErrorText>}
      {saved !== null && error === null ? <SavedNote text={saved} /> : null}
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
          <MasterSwitch on={data.master_switch} reauthentication={data.reauthentication} />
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
            className="space-y-2 rounded-lg border border-border bg-card p-4"
          >
            <h2 id="limits-heading" className="text-lg font-semibold">
              Limits per change and per day
            </h2>
            <LimitsForm limits={data.limits} />
          </section>
          <AccountLimits platforms={data.platforms} />
          <Ceilings settings={data} />
          <p className="text-sm text-muted-foreground">{UNDO_NOTICE}</p>
          <details className="text-sm">
            <summary className="cursor-pointer font-medium">
              Recent changes to these settings
            </summary>
            {data.events.length === 0 ? (
              <EmptyState
                compact
                className="mt-1"
                title="No change yet"
                ask="Ask your agent to read the guardrails and explain each limit."
                steps={["Changes you make on this page show up here."]}
              />
            ) : (
              <ul className="mt-1 space-y-1" aria-label="Setting changes">
                {data.events.map((e, n) => (
                  <li key={`${e.at}-${String(n)}`}>
                    <LocalTime value={e.at} /> · {e.setting} ={" "}
                    <code className="font-mono">{e.value}</code> · {e.actor}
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
