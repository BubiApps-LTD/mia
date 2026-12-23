// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { ArrowLeftIcon, CircleAlertIcon, ClockIcon } from "lucide-react";
import { type ReactNode, useState } from "react";

import { AUTH_QUERY_KEY } from "@/api/queries";
import { BrandLogo } from "@/components/brand-logo";
import { clearSessionEnded, type GoneKind, sessionEndedNote } from "@/components/human-link";
import { Field } from "@/components/form";
import { LoginForm } from "@/components/login-form";
import { Input } from "@/components/ui/input";
import { useResolvedTheme } from "@/theme/theme";

/**
 * The single-use pages an agent sends the human to (P24.07, J-14, J-40): credential entry, the per-action
 * review, the confirm page and the admin setup page. Each shows the drawn `M.I.A` lockup, a way back to the
 * panel and who asked, fits a 320 px wide phone, and has every state: signed out, session ended, link
 * expired, link already used, failed and done.
 */

/** The lockup and the exit, above every state of a human page. */
function Masthead() {
  const theme = useResolvedTheme();
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <BrandLogo variant="plate" ground={theme} name="M.I.A" className="h-10 w-auto" />
      <Link
        to="/"
        className="inline-flex items-center gap-1 text-sm font-medium underline underline-offset-4"
      >
        <ArrowLeftIcon aria-hidden="true" className="size-4" />
        Back to the panel
      </Link>
    </div>
  );
}

/** Who asked for this page: the agent's token or OAuth client name, and the project (untrusted text). */
export function Requester({ name, project }: { name: string; project?: string | null }) {
  return (
    <p className="text-sm break-words text-muted-foreground" data-requester="">
      Asked by <span className="font-medium text-foreground">{name}</span>
      {project === undefined || project === null || project === "" ? null : (
        <>
          {" "}
          for the project <span className="font-medium text-foreground">{project}</span>
        </>
      )}
      .
    </p>
  );
}

/** The frame of a human page: lockup, exit, then the page's own content. */
export function HumanPage({
  labelledBy,
  children,
  wide = false,
}: {
  labelledBy: string;
  children: ReactNode;
  wide?: boolean;
}) {
  return (
    <section
      aria-labelledby={labelledBy}
      data-human-page=""
      className={`mx-auto mt-2 w-full min-w-0 space-y-4 break-words sm:mt-6 ${wide ? "max-w-[720px]" : "max-w-[560px]"}`}
    >
      <Masthead />
      {children}
    </section>
  );
}

/** Signed out (or the session ended): the panel sign-in, then the same page with the same link. */
export function HumanSignIn({
  headingId,
  title,
  totp,
  ...rest
}: {
  headingId: string;
  title: string;
  totp: boolean;
  "data-connect-sign-in"?: string;
}) {
  const queryClient = useQueryClient();
  const [ended] = useState(sessionEndedNote);
  return (
    <HumanPage labelledBy={headingId}>
      <div
        className="space-y-4 rounded-xl border border-border bg-card p-4 text-card-foreground shadow-sm sm:p-8"
        {...rest}
      >
        <h1 id={headingId} className="text-xl font-semibold">
          {title}
        </h1>
        {ended ? (
          <p role="status" className="flex items-start gap-2 text-sm">
            <ClockIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
            Your session ended. Sign in again; this page opens again with the same link.
          </p>
        ) : null}
        <LoginForm
          totp={totp}
          onSignedIn={() => {
            clearSessionEnded();
            void queryClient.invalidateQueries({ queryKey: AUTH_QUERY_KEY });
          }}
        />
      </div>
    </HumanPage>
  );
}

/** MIA has no admin yet: the link cannot open; the agent makes a new one after the setup. */
export function HumanNotSetUp({ headingId, text }: { headingId: string; text: string }) {
  return (
    <HumanPage labelledBy={headingId}>
      <h1 id={headingId} className="text-xl font-semibold">
        MIA is not set up yet
      </h1>
      <p>{text}</p>
    </HumanPage>
  );
}

const GONE_TITLES: Record<GoneKind, string> = {
  expired: "This link has expired",
  used: "This link was already used",
  gone: "This link has expired or was already used",
};

const GONE_TEXT: Record<GoneKind, string> = {
  expired: "Each link works for a limited time. Nothing was saved or changed through it.",
  used: "Each link works once, and this one has done its job. Your agent already has the outcome.",
  gone: "Each link works once, for a limited time.",
};

/** The link no longer opens: what happened, and the one way on (a new link from the agent). */
export function LinkGone({ kind, headingId }: { kind: GoneKind; headingId: string }) {
  return (
    <HumanPage labelledBy={headingId}>
      <div role="status" className="space-y-2" data-link-gone={kind}>
        <h1 id={headingId} className="flex items-start gap-2 text-xl font-semibold">
          {kind === "expired" ? (
            <ClockIcon aria-hidden="true" className="mt-1 size-5 shrink-0" />
          ) : (
            <CircleAlertIcon aria-hidden="true" className="mt-1 size-5 shrink-0" />
          )}
          {GONE_TITLES[kind]}
        </h1>
        <p>{GONE_TEXT[kind]}</p>
        <p>Ask your agent for a new link if you still need this step.</p>
      </div>
    </HumanPage>
  );
}

/**
 * One re-authentication input (J-14): the password, or the authenticator code when two-factor sign-in is on.
 * It says "or a code" only where a code works, and it is never six code boxes.
 */
export function ReauthField({
  totp,
  value,
  onChange,
}: {
  totp: boolean;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <Field
      label={totp ? "Password or authenticator code" : "Password"}
      hint={
        totp
          ? "Type your panel password, or the 6-digit code from your authenticator app."
          : "Type your panel password again."
      }
    >
      {(id, hintId) => (
        <Input
          id={id}
          type="password"
          autoComplete={totp ? "one-time-code" : "current-password"}
          aria-describedby={hintId}
          value={value}
          onChange={(event) => {
            onChange(event.target.value);
          }}
        />
      )}
    </Field>
  );
}
