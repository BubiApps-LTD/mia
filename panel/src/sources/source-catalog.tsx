// SPDX-License-Identifier: AGPL-3.0-only

import { CircleCheck, Lock, Plus, Search, Share2 } from "lucide-react";
import { Link } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";

import type { ConnectionSummary, SourceCard } from "@/api/client";
import { useConnections, useSettings, useSourceCards } from "@/api/queries";
import { QueryFallback } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Kbd } from "@/components/ui/kbd";
import { StatusIcon, StatusText } from "@/connections/parts";
import { builtinHealth, cardHealth, DEMO_ONLY_TEXT } from "@/connections/state";
import { STATUS_PULSE_CLASS, useJustChanged } from "@/lib/motion";
import { cn } from "@/lib/utils";
import { NOT_SYNCING, ProviderDialog } from "@/sources/provider-dialog";
import { ProviderMark } from "@/sources/provider-mark";
import { SOURCE_MARKS_MODE } from "@/sources/provider-marks";
import {
  CARD_CATEGORIES,
  categoryLabel,
  connectedOf,
  isProviderId,
  LEVEL_TEXT,
  matchesSearch,
  TILE_SUBLINES,
} from "@/sources/shared";
import { FILTER_CHIP_CLASS, FILTER_CHIP_PRESSED_CLASS, FOCUS_RING_CLASS } from "@/theme/controls";

type Filter = SourceCard["category"] | "code" | "all";

/** The built-in ECB reference rates: no credential, so a tile without a dialog (on once MIA adds it). */
const ECB_WORDS = ["ecb", "european central bank", "exchange rates", "currency", "built in"];

/** Where most studios start (P13.22, V-25): tagged "Recommended" in the wizard's catalog. */
const RECOMMENDED: readonly string[] = ["revenuecat", "app_store_connect"];

/** GitHub is read through the Repositories tab (P8.01), so its tile is a link, not a dialog. */
const GITHUB_WORDS = ["github", "code", "repositories", "repository", "repo"];

function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return (
    target.isContentEditable ||
    target instanceof HTMLInputElement ||
    target instanceof HTMLTextAreaElement ||
    target instanceof HTMLSelectElement
  );
}

/**
 * P23.03 (ADR-0057): the one line under the tiles while vendor logos show; nothing when the
 * source-marks flag says text. The wizard puts it in its step actions, below the catalog, so the step
 * still fits one screen.
 */
export function TrademarkLine({ className }: { className?: string }) {
  if (SOURCE_MARKS_MODE !== "logos") return null;
  return (
    <p className={cn("text-xs text-muted-foreground", className)}>
      Logos are trademarks of their owners and show compatibility only.
    </p>
  );
}

/**
 * The source catalog (P13.07, ADR-0035): one component for the wizard's Sources step, the project's
 * Sources tab and Connections. Search ("/" focuses it), category chips with counts, the Shared /
 * Project-only legend, one tile per shipped source with its mark and state, and the built-in ECB tile.
 * A tile opens that provider's dialog, so exactly one provider form is ever on screen. With a project
 * the cards carry only its own project-level connections (U-09); without one, every connection.
 * `exclude` drops sources already listed above the catalog (the project's Sources tab, P13.20); the
 * GitHub tile ("Code") links to the Repositories tab; the wizard leaves it out (GitHub is its next step)
 * and names where most studios start, with a "Recommended" tag on those tiles (V-25).
 */
export function SourceCatalog({
  projectId,
  exclude = [],
  inWizard = false,
}: {
  projectId: string | null;
  exclude?: readonly string[];
  inWizard?: boolean;
}) {
  const cards = useSourceCards(projectId);
  // the tiles read the same status model as every other screen (P13.25), so they need the data state
  const summaries = useConnections().data;
  const search = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [chosen, setFilter] = useState<Filter>("all");
  const [open, setOpen] = useState<string | null>(null);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key !== "/" || event.ctrlKey || event.metaKey || event.altKey) return;
      if (isTyping(event.target) || open !== null) return;
      event.preventDefault();
      search.current?.focus();
    }
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  if (cards.data === undefined) {
    return <QueryFallback query={cards} label="the sources" shape="cards" count={9} />;
  }
  const all = cards.data.filter((c) => !exclude.includes(c.source));
  // the wizard's next step is GitHub itself, so its catalog has no GitHub tile and no "Code" chip
  // a category with no source on this screen has no chip (P13.32); a chosen one that empties falls back
  const categories = (inWizard ? CARD_CATEGORIES.filter((c) => c.id !== "code") : CARD_CATEGORIES)
    .map((c) => ({
      ...c,
      count: c.id === "code" ? 1 : all.filter((s) => s.category === c.id).length,
    }))
    .filter((c) => c.count > 0);
  const filter: Filter = categories.some((c) => c.id === chosen) ? chosen : "all";
  const total = all.length + (inWizard ? 1 : 2); // and the built-in ECB (and GitHub) tiles
  const connectedCount = all.filter((c) => connectedOf(c).length > 0).length;
  const recommended = (card: SourceCard) => inWizard && RECOMMENDED.includes(card.source);
  const matching = all
    .filter((c) => (filter === "all" || c.category === filter) && matchesSearch(c, query))
    .sort(
      (a, b) =>
        Number(connectedOf(b).length > 0) - Number(connectedOf(a).length > 0) ||
        Number(recommended(b)) - Number(recommended(a)),
    );
  // P24.05 (X-33): a source MIA cannot pull yet (the connector's `schedulable = False`, `syncs: false`)
  // and that has no connection is listed apart under "Coming", so the first screen offers what works
  const isComing = (card: SourceCard) => !card.syncs && connectedOf(card).length === 0;
  const shown = matching.filter((c) => !isComing(c));
  const coming = matching.filter(isComing);
  const q = query.trim().toLowerCase();
  const showEcb = filter === "all" && (q === "" || ECB_WORDS.some((w) => w.includes(q)));
  const showGithub =
    !inWizard &&
    (filter === "all" || filter === "code") &&
    (q === "" || GITHUB_WORDS.some((w) => w.includes(q)));
  // from every card, not only the listed ones: a source assigned in its open dialog moves to the list
  // above the catalog, and its dialog stays open until the owner closes it (P13.24)
  const selected = cards.data.find((c) => c.source === open);
  const filterLabel = filter === "all" ? null : categoryLabel(filter);

  return (
    <section className="@container space-y-3" aria-label="Source catalog">
      <div className="relative">
        <Search
          aria-hidden="true"
          className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground"
        />
        <Input
          ref={search}
          type="search"
          aria-label="Search sources"
          // R-15: no count in the label; the catalog differs per screen, so a number disagreed
          placeholder="Search sources, e.g. RevenueCat or ads"
          className="pr-10 pl-9"
          value={query}
          onChange={(event) => {
            setQuery(event.target.value);
          }}
        />
        <Kbd className="absolute top-1/2 right-3 -translate-y-1/2" aria-hidden="true">
          /
        </Kbd>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <div role="group" aria-label="Categories" className="flex flex-wrap gap-1.5">
          <Chip
            label="All"
            count={total}
            pressed={filter === "all"}
            onClick={() => {
              setFilter("all");
            }}
          />
          {categories.map((category) => (
            <Chip
              key={category.id}
              label={category.label}
              count={category.count}
              pressed={filter === category.id}
              onClick={() => {
                setFilter(category.id);
              }}
            />
          ))}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-muted-foreground">
        <span className="inline-flex items-center gap-1.5">
          <Share2 aria-hidden="true" className="size-3.5" />
          {LEVEL_TEXT.account.legend}
        </span>
        <span className="inline-flex items-center gap-1.5">
          <Lock aria-hidden="true" className="size-3.5" />
          {LEVEL_TEXT.project.legend}
        </span>
        {exclude.length > 0 ? null : (
          <span className="ml-auto">
            <strong className="text-foreground">{String(connectedCount)} connected</strong>
            {projectId === null ? "" : " to this project"}
          </span>
        )}
      </div>
      {inWizard ? (
        <p className="text-sm">Most studios start with RevenueCat and App Store Connect.</p>
      ) : null}
      {shown.length === 0 && coming.length === 0 && !showEcb && !showGithub ? (
        <div className="space-y-2 rounded-md border border-border p-4 text-sm" role="status">
          <p>
            No sources match &ldquo;{query.trim()}&rdquo;
            {filterLabel === null ? "" : ` in ${filterLabel}`}.
          </p>
          {filterLabel === null ? null : (
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                setFilter("all");
              }}
            >
              Search all categories
            </Button>
          )}
        </div>
      ) : (
        <ul
          aria-label="Sources"
          // R-15: grid items stretch, so every tile in a row (h-full) is as tall as the row
          className="grid gap-2 @lg:grid-cols-2 @2xl:grid-cols-3 @4xl:grid-cols-4"
        >
          {shown.map((card) => (
            <li key={card.source}>
              <Tile
                card={card}
                summaries={summaries}
                recommended={recommended(card)}
                onOpen={() => {
                  setOpen(card.source);
                }}
              />
            </li>
          ))}
          {showEcb ? (
            <li>
              <EcbTile summaries={summaries} />
            </li>
          ) : null}
          {showGithub ? (
            <li>
              <GithubTile projectId={projectId} />
            </li>
          ) : null}
        </ul>
      )}
      {coming.length === 0 ? null : (
        <section aria-labelledby="catalog-coming" className="space-y-2 pt-2">
          <h3 id="catalog-coming" className="text-sm font-semibold">
            Coming in a later version
          </h3>
          <p className="text-sm text-muted-foreground">
            MIA has no scheduled pull for these sources yet, so their keys cannot be saved.
          </p>
          <ul className="grid gap-2 @lg:grid-cols-2 @2xl:grid-cols-3 @4xl:grid-cols-4">
            {coming.map((card) => (
              <li key={card.source}>
                <Tile
                  card={card}
                  summaries={summaries}
                  recommended={false}
                  onOpen={() => {
                    setOpen(card.source);
                  }}
                />
              </li>
            ))}
          </ul>
        </section>
      )}
      {inWizard ? null : <TrademarkLine />}
      {selected === undefined ? null : (
        <ProviderDialog
          key={selected.source}
          card={selected}
          projectId={projectId}
          onClose={() => {
            setOpen(null);
          }}
        />
      )}
    </section>
  );
}

function Chip({
  label,
  count,
  pressed,
  onClick,
}: {
  label: string;
  count: number;
  pressed: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onClick}
      className={cn(
        "inline-flex h-8 items-center gap-1.5 rounded-md px-2.5 text-sm",
        FOCUS_RING_CLASS,
        pressed ? FILTER_CHIP_PRESSED_CLASS : FILTER_CHIP_CLASS,
      )}
    >
      {label}
      <span className={pressed ? "" : "text-muted-foreground"}>{String(count)}</span>
    </button>
  );
}

// V-40, P13.23: tiles are cards with a 1 px border and a hover elevation; 2 px stays on form controls
const TILE_CLASS =
  "flex h-full w-full items-center gap-2.5 rounded-lg border border-border bg-card p-2 text-left";

function Tile({
  card,
  summaries,
  recommended,
  onOpen,
}: {
  card: SourceCard;
  summaries: readonly ConnectionSummary[] | undefined;
  recommended: boolean;
  onOpen: () => void;
}) {
  const state = cardHealth(card, summaries);
  const shared = card.connection_level === "account";
  const level = LEVEL_TEXT[card.connection_level];
  // P13.13: when the state changes (Key not tested → Key verified) the tile's border pulses once
  const changed = useJustChanged(state === null ? "none" : state.text);
  return (
    <button
      type="button"
      onClick={onOpen}
      className={cn(
        TILE_CLASS,
        FOCUS_RING_CLASS,
        // P24.67: a size container, so the setup line can drop its visible level word on a narrow tile
        "@container transition-shadow hover:bg-accent hover:shadow-md",
        changed ? STATUS_PULSE_CLASS : null,
      )}
      data-source={card.source}
    >
      {isProviderId(card.source) ? <ProviderMark provider={card.source} /> : null}
      <span className="min-w-0 flex-1">
        {/* V-17: the name wraps to two lines instead of being cut off */}
        <span className="line-clamp-2 leading-tight font-medium break-words">
          <span className="sr-only">{state === null ? "Connect" : "Manage"}</span>{" "}
          {card.display_name}
        </span>
        {TILE_SUBLINES[card.source] === undefined || state !== null ? null : (
          // R-15: one clamped line, so a long hint never makes its tile taller than one more line
          <span className="line-clamp-1 text-xs leading-tight text-muted-foreground">
            {TILE_SUBLINES[card.source]}
          </span>
        )}
        {recommended ? (
          <Badge variant="secondary" className="mt-0.5" data-recommended="">
            Recommended
          </Badge>
        ) : null}
        {state === null ? (
          // P24.64, P24.66: the line wraps instead of being cut, so "~15 min to set up" fits at 320 px
          <span className="flex items-start gap-1 text-xs text-muted-foreground">
            {shared ? (
              <Share2 aria-hidden="true" className="mt-px size-3.5 shrink-0" />
            ) : (
              <Lock aria-hidden="true" className="mt-px size-3.5 shrink-0" />
            )}
            <span className="min-w-0" {...(card.syncs ? {} : { "data-not-syncing": "" })}>
              {/* P14.08: a source MIA cannot pull on a schedule yet says so instead of its setup time */}
              {/* P24.67: below 15rem (four columns at 1280x720) the level word is for screen readers only;
                  the Share/Lock icon and the legend above name it, and the minutes keep one line */}
              {card.syncs ? (
                card.setup_minutes === null ? (
                  level.name
                ) : (
                  <>
                    <span className="@max-[15rem]:sr-only">{`${level.name} · `}</span>
                    {`~${String(card.setup_minutes)} min to set up`}
                  </>
                )
              ) : (
                NOT_SYNCING
              )}
            </span>
          </span>
        ) : (
          <span className="flex min-w-0 items-center text-xs font-medium">
            {/* an expiring key still works: the screen reader hears that before the warning */}
            {state.kind === "expiring" ? <span className="sr-only">Key verified, </span> : null}
            {state.kind === "demo" && !card.syncs ? (
              // P24.55: a demo source MIA cannot connect for real yet says so, in two clamped lines
              <span className="flex min-w-0 items-start gap-1 [&_svg]:size-3.5">
                <StatusIcon health={state} />
                <span className="line-clamp-2 leading-tight">{DEMO_ONLY_TEXT}</span>
              </span>
            ) : (
              <StatusText health={state} className="[&_svg]:size-3.5" />
            )}
          </span>
        )}
      </span>
    </button>
  );
}

/**
 * P14.06, P24.55: the built-in ECB connection's real state (Syncing, Data available, Needs attention) once
 * its summary is loaded. Without one it says why from the Outbound calls row of Settings: off on a demo
 * install (the demo uses sample rates), or added when MIA's scheduler starts; "Built in" while loading.
 */
function EcbTile({ summaries }: { summaries: readonly ConnectionSummary[] | undefined }) {
  const settings = useSettings();
  const reason = settings.data?.outbound.find((row) => row.source === "ecb_fx")?.off_reason ?? null;
  const builtin = summaries?.find((c) => c.source === "ecb_fx" && !c.demo);
  const state =
    builtin === undefined || reason === "demo" || reason === "not_added"
      ? null
      : builtinHealth(builtin.sync);
  const text =
    reason === "demo"
      ? "Built in · off in the demo"
      : reason === "not_added"
        ? "Built in · starts with MIA's scheduler"
        : "Built in";
  return (
    <div className={TILE_CLASS} data-source="ecb_fx">
      <ProviderMark provider="ecb_fx" />
      <span className="min-w-0 flex-1">
        <span className="block font-medium">ECB exchange rates</span>
        {state === null ? (
          <span className="flex items-center gap-1 text-xs font-medium whitespace-nowrap text-muted-foreground">
            <CircleCheck aria-hidden="true" className="size-3.5 shrink-0" />
            <span className="truncate">{text}</span>
          </span>
        ) : (
          <span className="flex min-w-0 items-center text-xs font-medium">
            <StatusText health={state} className="[&_svg]:size-3.5" />
          </span>
        )}
      </span>
    </div>
  );
}

function GithubTile({ projectId }: { projectId: string | null }) {
  const className = cn(
    TILE_CLASS,
    FOCUS_RING_CLASS,
    "transition-shadow hover:bg-accent hover:shadow-md",
  );
  const body = (
    <>
      <ProviderMark provider="github" />
      <span className="min-w-0 flex-1">
        <span className="block truncate font-medium">GitHub</span>
        <span className="block truncate text-xs text-muted-foreground">
          Code · add repositories
        </span>
      </span>
    </>
  );
  return projectId === null ? (
    <Link to="/settings/repos" className={className} data-source="github">
      {body}
    </Link>
  ) : (
    <Link
      to="/projects/$projectId/repos"
      params={{ projectId }}
      className={className}
      data-source="github"
    >
      {body}
    </Link>
  );
}

/**
 * The catalog in a dialog with Close and Esc, opened by "Connect a source" where the page has
 * its own content (Connections). A tile's provider dialog opens on top of it.
 */
export function SourceCatalogDialog({ projectId }: { projectId: string | null }) {
  const [open, setOpen] = useState(false);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Button
        onClick={() => {
          setOpen(true);
        }}
      >
        <Plus aria-hidden="true" />
        Connect a source
      </Button>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-5xl">
        <DialogHeader>
          <DialogTitle>Connect a source</DialogTitle>
          {/* V-42: no keyboard hint in the description; Esc closing a dialog goes without saying */}
          <DialogDescription>Pick a source. Each one takes a few minutes.</DialogDescription>
        </DialogHeader>
        {open ? <SourceCatalog projectId={projectId} /> : null}
      </DialogContent>
    </Dialog>
  );
}
