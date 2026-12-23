// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { SETTINGS_PAGES } from "@/shell/nav";
import { Section, WithSettings } from "./shared";
import { PublicUrlSection } from "./public-url-section";
import { BackupsSection } from "./backups-section";
import { RetentionSection } from "./retention-section";
import { MasterKeySection } from "./master-key-section";
import { PasswordForm } from "./password-form";
import { TotpSettings } from "./totp-settings";
import { SessionsList } from "./sessions-list";
import { UpdateCheckSection } from "./update-check-section";
import { RepoReadDenySection } from "./repo-read-deny-section";
import { LogsSection } from "./logs-section";
import { AboutSection } from "./about-section";
import type { LogLevel } from "./settings-utils";

/**
 * The Settings frame (P13.12): the title and the sub-page links, each one a URL (`/settings/<page>`);
 * the chosen sub-page renders below.
 */
export function SettingsLayout({ children }: { children: ReactNode }) {
  return (
    <section className="space-y-6">
      <h1 className="text-2xl font-semibold">Settings</h1>
      <nav aria-label="Settings sections" className="border-b-2 border-border">
        <ul className="-mb-0.5 flex flex-wrap gap-1">
          {SETTINGS_PAGES.map(({ page, label }) => (
            <li key={page}>
              <Link
                to={`/settings/${page}`}
                activeOptions={{ exact: true, includeHash: false, includeSearch: false }}
                className="inline-flex h-9 items-center border-b-2 border-transparent px-3 text-sm font-medium text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none aria-[current=page]:border-primary aria-[current=page]:text-foreground"
              >
                {label}
              </Link>
            </li>
          ))}
        </ul>
      </nav>
      {children}
    </section>
  );
}

/** General: the public URL (remote access) and the update check. */
export function SettingsGeneralPage() {
  return (
    <WithSettings>
      {(state) => (
        <>
          <PublicUrlSection state={state} />
          <UpdateCheckSection state={state} />
        </>
      )}
    </WithSettings>
  );
}

/** Password & sign-in: password, two-factor sign-in, the one full sessions list and the master key. */
export function SettingsSecurityPage() {
  return (
    <WithSettings>
      {(state) => (
        <>
          <Section title="Password">
            <PasswordForm />
          </Section>
          <Section title="Two-factor sign-in">
            <TotpSettings enabled={state.security.totp_enabled} />
          </Section>
          <Section title="Sessions">
            <SessionsList showAgent />
          </Section>
          <MasterKeySection state={state} />
        </>
      )}
    </WithSettings>
  );
}

/** Backups: the local backups and how many to keep, and the data retention. */
export function SettingsBackupsPage() {
  return (
    <WithSettings>
      {(state) => (
        <>
          <BackupsSection state={state} />
          <RetentionSection state={state} />
        </>
      )}
    </WithSettings>
  );
}

/** Repos: the files agents never read in connected repositories. */
export function SettingsReposPage() {
  return (
    <div className="space-y-6">
      <RepoReadDenySection />
    </div>
  );
}

/** Logs: the newest records of the running service, from `?level=` when the URL names one (P24.31). */
export function SettingsLogsPage({ level }: { level?: LogLevel | undefined }) {
  return (
    <div className="space-y-6">
      <LogsSection initialLevel={level} />
    </div>
  );
}

/** About: version, license, data folder and the published generation. */
export function SettingsAboutPage() {
  return <WithSettings>{(state) => <AboutSection state={state} />}</WithSettings>;
}
