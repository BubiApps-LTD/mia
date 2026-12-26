// SPDX-License-Identifier: AGPL-3.0-only

import { Link, Navigate, useRouterState } from "@tanstack/react-router";
import {
  CableIcon,
  ChevronsUpDownIcon,
  DatabaseIcon,
  FolderIcon,
  HistoryIcon,
  HouseIcon,
  LogOutIcon,
  PlusIcon,
  SettingsIcon,
  ShieldCheckIcon,
  SparklesIcon,
  UserRoundIcon,
  type LucideIcon,
} from "lucide-react";
import { Fragment, type ReactNode, useEffect, useId } from "react";

import { QueryFallback } from "@/components/states";
import {
  useAuthStatus,
  useConnection,
  useDataCatalog,
  useProjects,
  useSystemInfo,
} from "@/api/queries";
import { BrandLogo } from "@/components/brand-logo";
import { parseDataSearch } from "@/data/search";
import { useNeedsYou } from "@/home/use-needs-you";
import { CommandPalette } from "@/shell/command-palette";
import { FreshnessPill } from "@/shell/freshness-pill";
import { ServerUnreachableBanner } from "@/shell/server-unreachable-banner";
import { SignOutButton } from "@/components/sign-out-button";
import { useSignOut } from "@/components/use-sign-out";
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from "@/components/ui/breadcrumb";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuBadge,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarProvider,
  SidebarTrigger,
  useSidebar,
} from "@/components/ui/sidebar";
import { cn } from "@/lib/utils";
import {
  activeNav,
  type Crumb,
  crumbsFor,
  drawsPlate,
  NAV_GROUPS,
  type NavItem,
  type NavKey,
  releaseVersion,
  titleFor,
} from "@/shell/nav";
import {
  THEME_LABELS,
  THEME_PREFERENCES,
  type ThemePreference,
  useThemePreference,
} from "@/theme/theme";
import { ThemeToggle } from "@/theme/theme-toggle";

const ICONS: Record<NavKey, LucideIcon> = {
  home: HouseIcon,
  approvals: ShieldCheckIcon,
  activity: HistoryIcon,
  projects: FolderIcon,
  data: DatabaseIcon,
  connections: CableIcon,
  agents: SparklesIcon,
  settings: SettingsIcon,
};

/**
 * The frame of the pages outside the shell (P13.04): login, the setup wizard and anything shown
 * before the browser is known to be signed in. The theme switch (sun/moon, V-14) and Sign out stay
 * reachable here.
 */
export function OuterFrame({ children }: { children: ReactNode }) {
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const plate = drawsPlate(pathname);
  return (
    <div className="min-h-screen">
      <header
        className={`mx-auto flex max-w-5xl items-center gap-4 px-6 pt-4 ${plate ? "justify-end" : "justify-between"}`}
      >
        {plate ? null : <BrandLogo variant="mark" />}
        <div className="flex items-center gap-4">
          <ThemeToggle />
          <SignOutButton />
        </div>
      </header>
      <main id="main" tabIndex={-1} className="mx-auto max-w-5xl p-6 focus:outline-none">
        {children}
      </main>
    </div>
  );
}

/**
 * Every signed-in page renders inside the app shell (ADR-0035): the sidebar, the breadcrumb and
 * the main region. A browser that is not signed in goes to /login (or /setup on a fresh install).
 * With `signedOutFallback` (the not-found page) a browser not known to be signed in sees the page
 * in the outer frame instead of being redirected.
 */
export function ShellGate({
  children,
  signedOutFallback = false,
}: {
  children: ReactNode;
  signedOutFallback?: boolean;
}) {
  const auth = useAuthStatus();
  const signedIn = auth.data !== undefined && auth.data.authenticated && !auth.data.setup_required;
  if (signedIn) return <AppShell>{children}</AppShell>;
  if (signedOutFallback) return <OuterFrame>{children}</OuterFrame>;
  if (auth.data?.setup_required) return <Navigate to="/setup" />;
  if (auth.data !== undefined) return <Navigate to="/login" />;
  return (
    <OuterFrame>
      <section className="space-y-2">
        <h1 className="text-2xl font-semibold">MIA</h1>
        <QueryFallback query={auth} label="the panel" />
      </section>
    </OuterFrame>
  );
}

function AppShell({ children }: { children: ReactNode }) {
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const crumbs = useCrumbs(pathname);
  const title = titleFor(crumbs);
  useEffect(() => {
    document.title = title;
  }, [title]);

  return (
    <SidebarProvider>
      <CloseDrawerOnNavigate pathname={pathname} />
      <Sidebar>
        <SidebarHeader className="gap-3 p-3">
          <Link
            to="/"
            className="rounded-md px-1 py-1 focus-visible:ring-2 focus-visible:ring-sidebar-ring focus-visible:outline-none"
          >
            <BrandLogo variant="plate" ground="dark" className="h-10" />
          </Link>
          {pathname === "/data" ? <DataScopeSwitcher /> : <ProjectSwitcher pathname={pathname} />}
        </SidebarHeader>
        <SidebarContent>
          <MainNav pathname={pathname} />
        </SidebarContent>
        <SidebarFooter className="p-3">
          <AccountMenu />
        </SidebarFooter>
      </Sidebar>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 items-center gap-3 border-b border-border px-6">
          <SidebarTrigger />
          <ShellBreadcrumb crumbs={crumbs} />
          <div className="ml-auto flex items-center gap-3">
            <CommandPalette />
            <FreshnessPill />
          </div>
        </header>
        <ServerUnreachableBanner />
        <main
          id="main"
          tabIndex={-1}
          className="mx-auto w-full max-w-6xl flex-1 p-6 focus:outline-none"
        >
          {children}
        </main>
      </div>
    </SidebarProvider>
  );
}

/**
 * Below 1024 px the sidebar is a drawer; following one of its links closes it. Rendered outside the
 * drawer, so opening the drawer does not run it.
 */
function CloseDrawerOnNavigate({ pathname }: { pathname: string }) {
  const { setOpenMobile } = useSidebar();
  useEffect(() => {
    setOpenMobile(false);
  }, [pathname, setOpenMobile]);
  return null;
}

/** The project id in a `/projects/$projectId/...` path, else null. */
function projectIdOf(pathname: string): string | null {
  const match = /^\/projects\/([^/]+)/.exec(pathname);
  return match?.[1] === undefined ? null : decodeURIComponent(match[1]);
}

function connectionIdOf(pathname: string): string | null {
  const match = /^\/connections\/([^/]+)/.exec(pathname);
  if (match?.[1] === undefined || match[1] === "unassigned") return null;
  return decodeURIComponent(match[1]);
}

function useCrumbs(pathname: string): Crumb[] {
  const projectId = projectIdOf(pathname);
  const connectionId = connectionIdOf(pathname);
  const projects = useProjects();
  const connection = useConnectionName(connectionId);
  const projectName =
    projectId === null ? undefined : projects.data?.find((p) => p.project_id === projectId)?.name;
  return crumbsFor(pathname, {
    project: () => projectName,
    connection: () => connection,
  });
}

function useConnectionName(connectionId: string | null): string | undefined {
  // Shares the connection page's query; nothing is fetched outside a connection's page.
  const detail = useConnection(connectionId ?? "", connectionId !== null);
  return detail.data?.connection.display_name;
}

function ShellBreadcrumb({ crumbs }: { crumbs: readonly Crumb[] }) {
  return (
    <Breadcrumb aria-label="Breadcrumb">
      <BreadcrumbList>
        {crumbs.map((crumb, index) => (
          <Fragment key={`${String(index)}-${crumb.label}`}>
            <BreadcrumbItem>
              {crumb.link === undefined ? (
                <BreadcrumbPage className="font-medium text-foreground">
                  {crumb.label}
                </BreadcrumbPage>
              ) : (
                <BreadcrumbLink asChild>
                  {crumb.link.to === "/projects/$projectId/overview" ? (
                    <Link
                      to="/projects/$projectId/overview"
                      params={{ projectId: crumb.link.projectId }}
                    >
                      {crumb.label}
                    </Link>
                  ) : (
                    <Link to={crumb.link.to}>{crumb.label}</Link>
                  )}
                </BreadcrumbLink>
              )}
            </BreadcrumbItem>
            {index < crumbs.length - 1 ? <BreadcrumbSeparator /> : null}
          </Fragment>
        ))}
      </BreadcrumbList>
    </Breadcrumb>
  );
}

/**
 * P24.05 (ux-audit X-17): on the Data page the sidebar switcher is the one project scope (`?project=`),
 * listing the projects the data catalog knows; the page has no select of its own. Choosing a project keeps
 * the tab and the rest of the Data URL; All projects includes data without a project.
 */
function DataScopeSwitcher() {
  const catalog = useDataCatalog();
  const search = useRouterState({ select: (s) => s.location.search as Record<string, unknown> });
  const scoped = typeof search.project === "string" ? search.project : undefined;
  const current =
    scoped === undefined
      ? "All projects"
      : (catalog.data?.projects.find((p) => p.project_id === scoped)?.name ?? scoped);
  return (
    <SidebarMenu>
      <SidebarMenuItem>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <SidebarMenuButton size="lg" className="border-2 border-sidebar-border">
              <span className="grid flex-1 text-left leading-tight">
                <span className="text-xs">Project</span>{" "}
                <span className="truncate font-semibold">{current}</span>
              </span>
              <ChevronsUpDownIcon className="ml-auto" aria-hidden="true" />
            </SidebarMenuButton>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="w-(--radix-dropdown-menu-trigger-width)">
            <DropdownMenuItem asChild>
              <Link
                to="/data"
                search={(prev: Record<string, unknown>) =>
                  parseDataSearch({ ...prev, project: undefined })
                }
              >
                All projects
              </Link>
            </DropdownMenuItem>
            {catalog.data?.projects.map((project) => (
              <DropdownMenuItem key={project.project_id} asChild>
                <Link
                  to="/data"
                  search={(prev: Record<string, unknown>) =>
                    parseDataSearch({ ...prev, project: project.project_id })
                  }
                >
                  {project.name}
                </Link>
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      </SidebarMenuItem>
    </SidebarMenu>
  );
}

function ProjectSwitcher({ pathname }: { pathname: string }) {
  const projects = useProjects();
  const projectId = projectIdOf(pathname);
  const current =
    projectId === null
      ? "All projects"
      : (projects.data?.find((p) => p.project_id === projectId)?.name ?? projectId);
  return (
    <SidebarMenu>
      <SidebarMenuItem>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <SidebarMenuButton size="lg" className="border-2 border-sidebar-border">
              <span className="grid flex-1 text-left leading-tight">
                <span className="text-xs">Project</span>{" "}
                <span className="truncate font-semibold">{current}</span>
              </span>
              <ChevronsUpDownIcon className="ml-auto" aria-hidden="true" />
            </SidebarMenuButton>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="w-(--radix-dropdown-menu-trigger-width)">
            <DropdownMenuItem asChild>
              <Link to="/projects">All projects</Link>
            </DropdownMenuItem>
            {projects.data?.map((project) => (
              <DropdownMenuItem key={project.project_id} asChild>
                <Link to="/projects/$projectId/overview" params={{ projectId: project.project_id }}>
                  {project.name}
                </Link>
              </DropdownMenuItem>
            ))}
            <DropdownMenuSeparator />
            <DropdownMenuItem asChild>
              <Link to="/projects" hash="new-project">
                <PlusIcon aria-hidden="true" />
                New project
              </Link>
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </SidebarMenuItem>
    </SidebarMenu>
  );
}

/**
 * The badge counts from Home's Needs you selector (P24.02, J-20): Approvals counts ad changes and held
 * memory edits waiting for the owner (U-02), Connections failing or expiring keys, open key pages and
 * unassigned items, Agents & access the access tokens that end within a week (P24.60); together they
 * equal Home's headline. A badge shows only once its queries answered.
 */
function useBadges(): Partial<Record<NavKey, string>> {
  const { badges: counts } = useNeedsYou();
  const badges: Partial<Record<NavKey, string>> = {};
  if (counts.approvals !== undefined) badges.approvals = String(counts.approvals);
  if (counts.connections !== undefined) badges.connections = String(counts.connections);
  if (counts.agents !== undefined) badges.agents = String(counts.agents);
  return badges;
}

const BADGE_WORDS: Partial<Record<NavKey, string>> = {
  approvals: "waiting for you",
  connections: "need you",
  agents: "expire soon",
};

function MainNav({ pathname }: { pathname: string }) {
  const active = activeNav(pathname);
  const badges = useBadges();
  const ids = useId();
  return (
    <nav aria-label="Main">
      {NAV_GROUPS.map((group) => {
        const labelId = `${ids}-${group.label}`;
        return (
          <SidebarGroup key={group.label}>
            <SidebarGroupLabel id={labelId} className="text-sidebar-foreground uppercase">
              {group.label}
            </SidebarGroupLabel>
            <SidebarGroupContent>
              <SidebarMenu aria-labelledby={labelId}>
                {group.items.map((item) => (
                  <NavLink
                    key={item.key}
                    item={item}
                    current={active === item.key ? (pathname === item.to ? "page" : "true") : null}
                    badge={badges[item.key]}
                  />
                ))}
              </SidebarMenu>
            </SidebarGroupContent>
          </SidebarGroup>
        );
      })}
    </nav>
  );
}

function NavLink({
  item,
  current,
  badge,
}: {
  item: NavItem;
  current: "page" | "true" | null;
  badge: string | undefined;
}) {
  const Icon = ICONS[item.key];
  return (
    <SidebarMenuItem>
      <SidebarMenuButton
        asChild
        isActive={current !== null}
        className={cn(badge !== undefined && "pr-10")}
      >
        <Link
          to={item.to}
          activeOptions={{ exact: true, includeHash: false, includeSearch: false }}
          aria-current={current ?? undefined}
        >
          <Icon aria-hidden="true" />
          <span>{item.label}</span>
        </Link>
      </SidebarMenuButton>
      {badge === undefined ? null : (
        // P24.94: the base badge turns its text bone on an active or hovered button; the count keeps its
        // ink text on the bone fill in every state, or the active item's number disappears
        <SidebarMenuBadge className="bg-sidebar-foreground text-sidebar peer-hover/menu-button:text-sidebar peer-data-[active=true]/menu-button:text-sidebar">
          {badge}
          <span className="sr-only"> {BADGE_WORDS[item.key]}</span>
        </SidebarMenuBadge>
      )}
    </SidebarMenuItem>
  );
}

function AccountMenu() {
  const [preference, choose] = useThemePreference();
  const system = useSystemInfo();
  const { signOut, busy, error } = useSignOut();
  const version = releaseVersion(system.data?.version);
  return (
    <>
      {error === null ? null : (
        <p
          role="alert"
          className="rounded-md bg-destructive-soft px-2 py-1 text-sm text-foreground"
        >
          {error}
        </p>
      )}
      <SidebarMenu>
        <SidebarMenuItem>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <SidebarMenuButton size="lg">
                <UserRoundIcon aria-hidden="true" />
                <span className="grid flex-1 text-left leading-tight">
                  <span className="font-semibold">Account</span>{" "}
                  <span className="text-xs">
                    {version === undefined ? "Theme, sign out" : `MIA ${version}`}
                  </span>
                </span>
                <ChevronsUpDownIcon className="ml-auto" aria-hidden="true" />
              </SidebarMenuButton>
            </DropdownMenuTrigger>
            <DropdownMenuContent side="top" align="start" className="min-w-56">
              <DropdownMenuLabel>Theme</DropdownMenuLabel>
              <DropdownMenuRadioGroup
                value={preference}
                onValueChange={(value) => {
                  choose(value as ThemePreference);
                }}
              >
                {THEME_PREFERENCES.map((p) => (
                  <DropdownMenuRadioItem key={p} value={p}>
                    {THEME_LABELS[p]}
                  </DropdownMenuRadioItem>
                ))}
              </DropdownMenuRadioGroup>
              <DropdownMenuSeparator />
              <DropdownMenuItem
                disabled={busy}
                onSelect={() => {
                  void signOut();
                }}
              >
                <LogOutIcon aria-hidden="true" />
                Sign out
              </DropdownMenuItem>
              {version === undefined ? null : (
                <>
                  <DropdownMenuSeparator />
                  <DropdownMenuLabel className="font-normal text-muted-foreground">
                    Version {version}
                  </DropdownMenuLabel>
                </>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
        </SidebarMenuItem>
      </SidebarMenu>
    </>
  );
}
