// SPDX-License-Identifier: AGPL-3.0-only

import { Link, Navigate, useRouterState } from "@tanstack/react-router";
import {
  CableIcon,
  ChevronsUpDownIcon,
  DatabaseIcon,
  FolderIcon,
  InboxIcon,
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
  useActions,
  useAuthStatus,
  useConnection,
  useProjects,
  useSystemInfo,
  useUnassigned,
} from "@/api/queries";
import { BrandLogo } from "@/components/brand-logo";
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
  projects: FolderIcon,
  approvals: ShieldCheckIcon,
  data: DatabaseIcon,
  connections: CableIcon,
  unassigned: InboxIcon,
  agents: SparklesIcon,
  settings: SettingsIcon,
};

/**
 * The frame of the pages outside the shell (P13.04): login, the setup wizard and anything shown
 * before the browser is known to be signed in. The theme switch (sun/moon, V-14) and Sign out stay
 * reachable here.
 */
export function OuterFrame({ children }: { children: ReactNode }) {
  return (
    <div className="min-h-screen">
      <header className="mx-auto flex max-w-5xl items-center justify-between gap-4 px-6 pt-4">
        <BrandLogo variant="mark" />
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
            <BrandLogo variant="mark" />
          </Link>
          <ProjectSwitcher pathname={pathname} />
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
        </header>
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
              <Link to="/">All projects</Link>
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
              <Link to="/" hash="new-project">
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

/** The badge counts: approvals waiting for the owner (U-02) and items no project owns yet. */
function useBadges(): Partial<Record<NavKey, string>> {
  const actions = useActions("open");
  const unassigned = useUnassigned();
  const badges: Partial<Record<NavKey, string>> = {};
  const pending = actions.data?.pending_approval ?? 0;
  if (pending > 0) badges.approvals = String(pending);
  const data = unassigned.data;
  if (data !== undefined) {
    const count = data.campaigns.length + data.store_apps.length + data.ad_units.length;
    if (count > 0) badges.unassigned = `${String(count)}${data.truncated ? "+" : ""}`;
  }
  return badges;
}

const BADGE_WORDS: Partial<Record<NavKey, string>> = {
  approvals: "waiting for approval",
  unassigned: "without a project",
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
                {group.items.map((item) => {
                  // V-28: "Needs assignment (n)" only while something waits; the count is in the label
                  if (item.key === "unassigned") {
                    const count = badges.unassigned;
                    if (count === undefined) return null;
                    return (
                      <NavLink
                        key={item.key}
                        item={{ ...item, label: `Needs assignment (${count})` }}
                        current={active === item.key ? "page" : null}
                        badge={undefined}
                      />
                    );
                  }
                  return (
                    <NavLink
                      key={item.key}
                      item={item}
                      current={
                        active === item.key ? (pathname === item.to ? "page" : "true") : null
                      }
                      badge={badges[item.key]}
                    />
                  );
                })}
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
        className={cn(item.sub === true && "pl-8 text-xs", badge !== undefined && "pr-10")}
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
        <SidebarMenuBadge className="bg-sidebar-primary text-sidebar-primary-foreground">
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
