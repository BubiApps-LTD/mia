// SPDX-License-Identifier: AGPL-3.0-only

import type { ActionReview, ProposalReview, WriteSettings } from "@/api/client";
import { useWriteSettings } from "@/api/queries";
import { adState } from "@/actions/inbox";
import { utcInText } from "@/lib/time";

export type RejectCode = NonNullable<ActionReview["reject_reason_code"]>;

/** P24.12: the five reject codes the agent reads back from `actions_get`, in the panel's words. */
export const REJECT_CODES: readonly (readonly [RejectCode, string])[] = [
  ["too_large", "The change is too large"],
  ["wrong_target", "Wrong campaign or ad set"],
  ["stale_data", "Based on stale data"],
  ["not_now", "Not now"],
  ["other", "Other (say why)"],
];
export const REJECT_TEXT_MAX = 500;

export function rejectCodeLabel(code: string): string {
  return REJECT_CODES.find(([value]) => value === code)?.[1] ?? code;
}

export const PLATFORM_LABELS: Record<string, string> = {
  google_ads: "Google Ads",
  meta_ads: "Meta Ads",
  apple_ads: "Apple Ads",
  tiktok_ads: "TikTok Ads",
};

/**
 * What Undo can and cannot do (V-15, P13.23), shown next to every Undo: the panel's own wording of the
 * engine's notice, which stays in the API for agents.
 */
export const UNDO_NOTICE =
  "Undo restores the old setting. It can't refund money already spent or restore the platform's learning phase.";

export function platformLabel(source: string): string {
  return PLATFORM_LABELS[source] ?? source;
}

/**
 * The one sentence every proposal, review and outcome of a `mia demo` ad connection carries (P24.54,
 * INDIE-05): an approved change runs on MIA's demo sandbox and never reaches the platform.
 */
export function demoSandboxText(source: string): string {
  return `Demo sandbox: nothing is sent to ${platformLabel(source)}.`;
}

/**
 * Where a change is applied and read back, in words (P24.54): "the demo sandbox" for an action of a demo
 * connection (`demo_sandbox`), else the platform's name.
 */
export function sourceWord(action: { source: string; demo_sandbox?: boolean }): string {
  return action.demo_sandbox === true ? "the demo sandbox" : platformLabel(action.source);
}

/** An action status in the one word the inbox, the proposal page and the review page use (P24.25). */
export function statusLabel(status: string): string {
  return adState(status).word;
}

/** A platform value as plain text (strings as they are, anything else as JSON). */
export function valueText(value: unknown): string {
  if (value === null || value === undefined) return "none";
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}

/** "set_daily_budget" -> "set daily budget". */
export function words(name: string): string {
  return name.replaceAll("_", " ");
}

/** "set_daily_budget" -> "Set daily budget". */
export function sentence(name: string): string {
  const text = words(name);
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** The entity kinds in words: "adset/123" reads "Ad set 123". */
export const ENTITY_WORDS: Record<string, string> = {
  campaign: "Campaign",
  adset: "Ad set",
  adgroup: "Ad group",
  ad: "Ad",
};

/** Per connection ID, its synced campaigns' names by campaign ID (P24.26). */
export type CampaignNames = ReadonlyMap<string, ReadonlyMap<string, string | null>>;

/** The synced campaign names of every ad account in the write settings (manage/guardrails.py). */
export function campaignNamesOf(settings: WriteSettings | undefined): CampaignNames {
  return new Map(
    (settings?.platforms ?? []).flatMap((p) =>
      p.accounts.map(
        (a) => [a.connection_id, new Map(a.campaigns.map((c) => [c.campaign_id, c.name]))] as const,
      ),
    ),
  );
}

/**
 * True once the write settings say the master switch is off (P24.50): every approve control is disabled.
 * While they load it is false; the engine refuses an approval while the switch is off anyway.
 */
export function useWritesOff(): boolean {
  return useWriteSettings().data?.master_switch === false;
}

/**
 * The one sentence that says when MIA asks for re-authentication (P24.51): `WriteSettings.reauthentication`
 * as the engine builds it from its rules, `null` until the write settings load. Shown verbatim by
 * `ReauthSentence` on Guardrails, the inbox decision bar, the proposal page and the review page.
 */
export function useReauthSentence(): string | null {
  return useWriteSettings().data?.reauthentication ?? null;
}

/** The synced campaign names, empty until the write settings load (P24.26). */
export function useCampaignNames(): CampaignNames {
  return campaignNamesOf(useWriteSettings().data);
}

/**
 * An entity in words: the synced campaign's name, else "Campaign 123". `campaigns` is the entity's own
 * connection's campaigns, as two platforms can share a campaign ID (P13.29).
 */
export function entityName(
  entity: string,
  campaigns: ReadonlyMap<string, string | null> | undefined,
): string {
  const slash = entity.indexOf("/");
  if (slash < 0) return entity;
  const kind = entity.slice(0, slash);
  const id = entity.slice(slash + 1);
  const name = kind === "campaign" ? campaigns?.get(id) : undefined;
  if (name !== undefined && name !== null && name.trim() !== "") return name;
  return `${ENTITY_WORDS[kind] ?? sentence(kind)} ${id}`;
}

/** The synced name of the connection's campaign, or null when it was not synced (or has no name). */
export function campaignName(
  campaignId: string,
  connectionId: string,
  names: CampaignNames,
): string | null {
  const name = names.get(connectionId)?.get(campaignId);
  return name === undefined || name === null || name.trim() === "" ? null : name;
}

/**
 * The entity of an ad change in words (P24.26): a campaign by its synced name ("Kite Notes android us"),
 * an ad set or ad group inside it ("Ad set 1202 in Kite Notes android us"), else "Campaign 123" /
 * "Ad set 1202". Names are source text: shown as plain text, never cut (S-08).
 */
export function entityLabel(
  entity: string,
  campaignId: string,
  connectionId: string,
  names: CampaignNames,
): string {
  const own = entityName(entity, names.get(connectionId));
  if (entity.startsWith("campaign/")) return own;
  const parent = campaignName(campaignId, connectionId, names);
  return parent === null ? own : `${own} in ${parent}`;
}

/**
 * The panel's plain words for each catalog action type (P13.26, R-07). The catalog's own descriptions carry
 * the parameter syntax agents need over MCP, so the panel never shows them; it uses this map instead.
 */
const ACTION_TEXT: Record<string, { label: string; hint: string }> = {
  set_status: {
    label: "Pause or resume a campaign",
    hint: "Pause or resume a campaign, ad group or ad.",
  },
  set_daily_budget: {
    label: "Change a daily budget",
    hint: "Raise or lower a campaign's daily budget.",
  },
  set_bid_target: {
    label: "Change a bid target",
    hint: "Adjust a target CPA or ROAS within the current bid strategy. The strategy itself never changes.",
  },
  keywords_add: { label: "Add keywords", hint: "Add keywords to an ad group." },
  negative_keywords_add: {
    label: "Add negative keywords",
    hint: "Add negative keywords to a campaign or ad group.",
  },
  targeting_countries: {
    label: "Change target countries",
    hint: "Add or remove countries a campaign targets.",
  },
};

/** "Change a daily budget"; an action type the map does not know reads as its words. */
export function actionLabel(actionType: string): string {
  return ACTION_TEXT[actionType]?.label ?? sentence(actionType);
}

/**
 * The one label pair of every approval screen (P24.52): the value read from the platform when the change
 * was suggested is "Before", the value the change sets is "After" (ValuesTable, DiffTable, StackedDiff).
 */
export const VALUE_LABELS = { before: "Before", after: "After" } as const;

/** "Before: read from Google Ads at" — the caption of a diff, followed by its UTC time (P24.52). */
export function beforeCaption(source: string): string {
  return `${VALUE_LABELS.before}: read from ${platformLabel(source)} at`;
}

/** "campaign Kite Notes android us", "ad set 1202 in Kite Notes android us", "campaign 123" (P24.52). */
function entityObject(
  entity: string,
  campaignId: string,
  connectionId: string,
  names: CampaignNames,
): string {
  const slash = entity.indexOf("/");
  if (slash < 0) return entity;
  const kind = entity.slice(0, slash);
  const id = entity.slice(slash + 1);
  const word = (ENTITY_WORDS[kind] ?? sentence(kind)).toLowerCase();
  if (kind === "campaign") return `${word} ${campaignName(id, connectionId, names) ?? id}`;
  const parent = campaignName(campaignId, connectionId, names);
  return parent === null ? `${word} ${id}` : `${word} ${id} in ${parent}`;
}

/**
 * A title that names the concrete action (P24.52): "Pause campaign Willow Fern android sea", "Resume
 * campaign …", "Pause ad set 1202 in Kite Notes android us", "Set the daily budget of Kite Notes android
 * us to 45.00 USD", "Set the bid target of Ad set 7 to 2.10 USD". Without the diff (a list brief) or for
 * any other type it reads "<action label> on <entity>". Values as the platform reported them (U-01).
 */
export function actionTitle(
  action: Pick<ActionReview, "action_type" | "entity" | "campaign_id" | "connection_id"> &
    Partial<Pick<ActionReview, "diff" | "before" | "params">>,
  names: CampaignNames,
): string {
  const entity = entityLabel(action.entity, action.campaign_id, action.connection_id, names);
  const diff = action.diff ?? [];
  const currency = actionCurrency({ before: action.before ?? {}, params: action.params ?? {} });
  if (action.action_type === "set_status") {
    const row = diff.find((d) => d.field === "status");
    const after = row === undefined ? null : statusValueText(row.after);
    const object = entityObject(action.entity, action.campaign_id, action.connection_id, names);
    if (after === "Paused") return `Pause ${object}`;
    if (after === "Active") return `Resume ${object}`;
  }
  if (action.action_type === "set_daily_budget") {
    const row = diff.find((d) => d.field === "daily_budget");
    if (row !== undefined) {
      return `Set the daily budget of ${entity} to ${fieldValueText(row.field, row.after, currency)}`;
    }
  }
  if (action.action_type === "set_bid_target") {
    const row = diff[0];
    if (row !== undefined) {
      return `Set the bid target of ${entity} to ${fieldValueText(row.field, row.after, currency)}`;
    }
  }
  return `${actionLabel(action.action_type)} on ${entity}`;
}

/** One plain sentence on what the action type does; never the catalog's parameter syntax. */
export function actionHint(actionType: string, catalogText: string): string {
  return ACTION_TEXT[actionType]?.hint ?? catalogText.replace(/\s*\(params:[^)]*\)/g, "");
}

/** Built-in platform limits whose catalog wording reads like a spec, in the panel's words (R-07). */
const CONSTRAINT_TEXT: Record<string, string> = {
  "App campaign strategy type is locked: only the tCPA/tROAS value changes.":
    "App campaigns keep their bid strategy. Only the target CPA or ROAS value can change.",
  "Ad group pause in App campaigns follows SP-09; legacy App campaigns are rejected.":
    "Ad groups in App campaigns can be paused only where Google allows it. Older (legacy) App campaigns are refused.",
  "The budget is an average daily budget: daily spend can reach 2 times this amount.":
    "Google treats the budget as an average. Spend on a single day can reach twice the daily budget.",
};

export function constraintText(constraint: string): string {
  return CONSTRAINT_TEXT[constraint] ?? constraint;
}

/**
 * The fields whose value is an amount of money in the action's currency, as the connectors' write plans
 * name them (the connectors' writes.py: budgets, money bids and the target CPA). A ROAS is a ratio, not money.
 */
export const MONEY_FIELDS: ReadonlySet<string> = new Set([
  "daily_budget",
  "default_bid",
  "bid",
  "bid_amount",
  "target_cpa",
  "bid_price",
  "conversion_bid_price",
  "deep_cpa_bid",
]);

/** P24.88: MIA's records hold a later change on a pending action's entity, so its Before value may be gone. */
export function entityMayHaveChanged(
  action: Pick<ActionReview, "status" | "entity_changed_since" | "entity_may_have_changed">,
): boolean {
  return (
    action.status === "pending_approval" &&
    (action.entity_changed_since != null || action.entity_may_have_changed)
  );
}

/**
 * The currency an action's amounts are in: the source-reported `before.currency` (every budget plan reads
 * it as a touched field), else the `params.currency` the agent gave, else none (P24.25).
 */
export function actionCurrency(action: Pick<ActionReview, "before" | "params">): string | null {
  for (const holder of [action.before, action.params] as unknown[]) {
    if (typeof holder === "object" && holder !== null) {
      const currency = (holder as Record<string, unknown>).currency;
      if (typeof currency === "string" && currency.trim() !== "")
        return currency.trim().toUpperCase();
    }
  }
  return null;
}

const FIELD_LABELS: Record<string, string> = {
  status: "Status",
  daily_budget: "Daily budget",
  default_bid: "Default bid",
  bid: "Bid",
  bid_amount: "Bid amount",
  target_cpa: "Target CPA",
  target_roas: "Target ROAS",
  roas_average_floor: "Minimum ROAS",
  roas_bid: "ROAS bid",
  bid_price: "Bid",
  conversion_bid_price: "Conversion bid",
  deep_cpa_bid: "Deep-funnel CPA bid",
  bidding_strategy_type: "Bid strategy",
  bid_strategy: "Bid strategy",
  budget_resource: "Campaign budget",
  countries: "Countries",
  location_ids: "Locations",
  keywords: "Keywords",
  negative_keywords: "Negative keywords",
  currency: "Currency",
};

/** "daily_budget" -> "Daily budget"; a field the map does not know reads as its words. */
export function fieldLabel(field: string): string {
  const known = FIELD_LABELS[field];
  if (known !== undefined) return known;
  const text = words(field);
  return text.charAt(0).toUpperCase() + text.slice(1);
}

const STATUS_VALUES: Record<string, string> = {
  ENABLE: "Active",
  ENABLED: "Active",
  ACTIVE: "Active",
  DISABLE: "Paused",
  PAUSED: "Paused",
};

/** A platform's entity status in one pair of words: ENABLE/ENABLED/ACTIVE -> Active, DISABLE/PAUSED -> Paused. */
export function statusValueText(value: unknown): string {
  return typeof value === "string"
    ? (STATUS_VALUES[value.toUpperCase()] ?? value)
    : valueText(value);
}

/**
 * A field's value as the panel shows it: an amount with its currency ("40.00 USD"), a status in words,
 * anything else as `valueText`. It appends the source-reported currency code only and computes nothing (U-01).
 */
export function fieldValueText(field: string, value: unknown, currency: string | null): string {
  if (field === "status") return statusValueText(value);
  // P24.49: a budget resource path ("customers/1/campaignBudgets/3") reads "Budget 3"; the path stays in
  // Technical details
  if (field === "budget_resource" && typeof value === "string" && value.trim() !== "") {
    return `Budget ${value.trim().split("/").pop() ?? value}`;
  }
  if (
    currency !== null &&
    MONEY_FIELDS.has(field) &&
    (typeof value === "string" || typeof value === "number")
  ) {
    return `${String(value)} ${currency}`;
  }
  return valueText(value);
}

/** The diff's values the change sets, each with its currency or status word: "45.00 USD" (P24.52). */
export function afterText(action: Pick<ActionReview, "diff" | "before" | "params">): string {
  const currency = actionCurrency(action);
  return action.diff.map((d) => fieldValueText(d.field, d.after, currency)).join(", ");
}

/**
 * One ad change in one line (P24.27): every diff field with its value before and after, then the entity and
 * the platform: "Daily budget 40.00 USD → 45.00 USD on Kite Notes android us (Google Ads)". The reject sheet
 * and the review outcome restate the change with it. Values as the platform reported them (U-01).
 */
export function changeText(
  action: Pick<
    ActionReview,
    "diff" | "before" | "params" | "entity" | "campaign_id" | "connection_id" | "source"
  >,
  names: CampaignNames,
): string {
  const currency = actionCurrency(action);
  const fields = action.diff
    .map(
      (d) =>
        `${fieldLabel(d.field)} ${fieldValueText(d.field, d.before, currency)} → ${fieldValueText(d.field, d.after, currency)}`,
    )
    .join("; ");
  const target = entityLabel(action.entity, action.campaign_id, action.connection_id, names);
  return `${fields} on ${target} (${platformLabel(action.source)})`;
}

/**
 * The applied outcome's read-back in words (P24.27). The engine reports applied only when every changed
 * field holds on the platform (approval.py), so the page says so; a read-back time it recorded is shown.
 */
export function readBackMatchText(detail: string | null, platform: string): string {
  const m =
    detail === null ? null : /^read-back at (.+?) matches every changed field$/.exec(detail.trim());
  if (m !== null)
    return `MIA read it back from ${platform} at ${utcInText(m[1] ?? "")} and it matches.`;
  const plain = `MIA read it back from ${platform} and it matches.`;
  return detail === null ? plain : `${plain} ${engineDetailText(utcInText(detail), platform)}`;
}

/** Each guardrail rule (actions/guardrails.py) and settings limit in the panel's words (V-15). */
export const RULE_LABELS: Record<string, string> = {
  budget_increase_per_action: "Max budget increase per change",
  budget_decrease_per_action: "Max budget decrease per change",
  bid_target_change_per_action: "Max bid target change",
  countries_added_per_action: "Max countries added per change",
  keywords_added_per_action: "Max keywords added per change",
  actions_applied_per_day: "Max changes per day",
  daily_budget_ceiling_per_entity: "Daily budget ceiling",
  start_paused_entity: "Starting a paused campaign",
  daily_budget_increase_per_account: "Daily budget increase per account",
  budget_changes_per_hour: "Max budget changes per hour",
};

const WITHIN = "within the limit";

/** "Max budget increase per change: 12.5% (limit 50%) · within the limit". */
export function guardrailText(check: {
  rule: string;
  limit: string;
  value: string;
  result: string;
}): string {
  const label = RULE_LABELS[check.rule] ?? fieldLabel(check.rule);
  const result = check.result === "pass" ? WITHIN : check.result;
  const value =
    check.value === WITHIN ? `limit ${check.limit}` : `${check.value} (limit ${check.limit})`;
  return `${label}: ${value} · ${result}`;
}

function clause(text: string): string {
  return text.trim().replace(/[.;]+$/, "");
}

/** How the engine starts the note of a guardrail refusal (`GUARDRAIL_PREFIX`, actions/manual.py). */
export const GUARDRAIL_PREFIX = "guardrail: ";

/** The field names an engine note lists ("daily_budget, budget_resource") in the panel's labels (P24.49). */
function fieldWords(text: string): string {
  return text.replace(
    /\b[a-z]+(?:_[a-z]+)+\b|\b(?:status|countries|keywords|bid|currency)\b/g,
    (name) => fieldLabel(name),
  );
}

type KeptReadBack = NonNullable<ProposalReview["events"][number]["read_back"]>;

/**
 * What the platform shows now, from the read-back MIA kept (P24.49): "What is live on Google Ads now (read
 * 2026-10-31 10:00 UTC):" and one sentence per field from the engine's own outcome. A changed field that
 * holds "is now" its value; one that holds only through a moved dependency "reads" it, "but through the
 * moved campaign budget", so MIA can't confirm it; one that does not hold is "not the" value MIA sent. A
 * staleness read (nothing was sent) says what each changed field is now and what it was when suggested.
 * Values as the platform reported them; nothing is computed (U-01). Live values are plain text (S-08).
 */
export function liveNowSentences(
  action: Pick<ActionReview, "before" | "params" | "entity" | "diff">,
  readBack: KeptReadBack,
  platform: string,
): string[] {
  const currency = actionCurrency(action);
  const changed = new Set(action.diff.map((d) => d.field));
  const value = (field: string, v: unknown) => fieldValueText(field, v, currency);
  const head = `What is live on ${platform} now (read ${utcInText(readBack.read_at)}):`;
  const kind = action.entity.includes("/")
    ? action.entity.slice(0, action.entity.indexOf("/"))
    : "";
  const entity = (ENTITY_WORDS[kind] ?? "entity").toLowerCase();
  const moved = readBack.fields
    .filter(
      (f) =>
        !changed.has(f.field) && (f.outcome ?? (f.held ? null : "not_applied")) === "not_applied",
    )
    .map((f) => fieldLabel(f.field).toLowerCase());
  const lines = readBack.fields.map((f) => {
    const label = fieldLabel(f.field);
    const live = value(f.field, f.live);
    const expected = value(f.field, f.expected);
    if (readBack.check === "staleness") {
      // P24.74: a field the check read and found unchanged is kept too
      return f.held
        ? `${label} is still ${live}.`
        : `${label} is now ${live}; it was ${expected} when suggested.`;
    }
    const outcome = f.outcome ?? (f.held ? "applied" : "not_applied");
    switch (outcome) {
      case "applied":
        return `${label} is now ${live}.`;
      case "unchanged":
        return `${label} is still ${live}.`;
      case "not_confirmed":
        return `${label} reads ${live}, but through the moved ${moved.length > 0 ? moved.join(" and ") : "dependency"}, so MIA can't confirm it holds on this ${entity}.`;
      default:
        return changed.has(f.field)
          ? `${platform} now shows ${label} ${live}, not the ${expected} MIA sent.`
          : `${label} is now ${live}, not ${expected} as when suggested.`;
    }
  });
  return [head, ...lines];
}

/**
 * An engine note (actions/approval.py) as a sentence (P24.25): its fixed prefixes ("sent, but the read-back
 * failed (X)", "outcome unknown, not retried: X", "the platform refused it: X", "read-back at <time>: …")
 * read in words, with its instant in the UTC format. A note it does not know is quoted after
 * "What MIA recorded:" exactly as written.
 */
export function engineDetailText(detail: string, platform: string): string {
  let text = detail.trim();
  const nothingSent = /;\s*nothing was sent$/.exec(text);
  if (nothingSent !== null) text = text.slice(0, nothingSent.index);
  const tail = nothingSent === null ? "" : " Nothing was sent.";
  let m: RegExpExecArray | null;
  if (text.startsWith(GUARDRAIL_PREFIX)) {
    return `A guardrail stopped it before anything was sent: ${clause(text.slice(GUARDRAIL_PREFIX.length))}.`;
  }
  if ((m = /^applied manually in the platform UI; (.+)$/.exec(text)) !== null) {
    return `You applied it in ${platform} yourself. ${engineDetailText(m[1] ?? "", platform)}`;
  }
  if ((m = /^not verified: (.+)$/.exec(text)) !== null) {
    return `Not verified yet. ${engineDetailText(m[1] ?? "", platform)}`;
  }
  if ((m = /^the live read failed \((.+)\)$/.exec(text)) !== null) {
    return `MIA could not read the live value from ${platform} (${m[1] ?? ""}).`;
  }
  if ((m = /^sent, but the read-back failed \((.+)\)$/.exec(text)) !== null) {
    return `MIA sent it, but reading the result back from ${platform} failed (${m[1] ?? ""}).`;
  }
  if ((m = /^outcome unknown, not retried: (.+)$/.exec(text)) !== null) {
    return `MIA did not get ${platform}'s answer and did not send it again: ${clause(m[1] ?? "")}.`;
  }
  if ((m = /^the platform refused it: (.+)$/.exec(text)) !== null) {
    return `${platform} refused it: ${clause(m[1] ?? "")}.${tail}`;
  }
  if ((m = /^apply it in the platform UI: (.+)$/.exec(text)) !== null) {
    return `Apply it in ${platform} yourself: ${clause(m[1] ?? "")}.`;
  }
  if ((m = /^read-back at (.+?) matches every changed field$/.exec(text)) !== null) {
    return `MIA read it back from ${platform} at ${utcInText(m[1] ?? "")} and every changed field matches.`;
  }
  if ((m = /^read-back at (.+?) shows (.+)$/.exec(text)) !== null) {
    return `MIA read it back from ${platform} at ${utcInText(m[1] ?? "")}: it shows ${fieldWords(clause(m[2] ?? ""))}.`;
  }
  if ((m = /^read-back at (.+?): (.+)$/.exec(text)) !== null) {
    return `MIA read it back from ${platform} at ${utcInText(m[1] ?? "")}: ${fieldWords(clause(m[2] ?? ""))}.`;
  }
  if ((m = /^changed on the platform since the proposal: (.+)$/.exec(text)) !== null) {
    return `It changed on ${platform} since it was suggested: ${fieldWords(clause(m[1] ?? ""))}.${tail}`;
  }
  return `What MIA recorded: "${detail}".`;
}
