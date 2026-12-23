// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { type SyntheticEvent, useState } from "react";
import { errorMessage, useApi } from "@/api/context";
import { READ_DENY_QUERY_KEY, useRepoReadDeny } from "@/api/queries";
import { QueryFallback } from "@/components/states";
import { Field } from "@/components/form";
import { Button } from "@/components/ui/button";
import { Section, Outcome } from "./shared";

export function RepoReadDenySection() {
  const deny = useRepoReadDeny();
  return (
    <Section title="Files agents cannot access">
      <p className="text-sm">
        Agents never read, search or list these files in connected repositories. The built-in list
        covers environment files, keys, certificates and keystores; add your own patterns below.
      </p>
      <QueryFallback query={deny} label="the protected files" />
      {deny.data === undefined ? null : (
        <ReadDenyForm built={deny.data.built_in} extra={deny.data.extra} />
      )}
    </Section>
  );
}

function ReadDenyForm({ built, extra }: { built: string[]; extra: string[] }) {
  const client = useApi();
  const queryClient = useQueryClient();
  const [text, setText] = useState(extra.join("\n"));
  const [saved, setSaved] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function save(event: SyntheticEvent) {
    event.preventDefault();
    setSaved(null);
    setError(null);
    const patterns = text
      .split("\n")
      .map((line) => line.trim())
      .filter((line) => line !== "");
    const { data, error: failure } = await client.PUT("/api/github/read-deny", {
      body: { extra: patterns },
    });
    if (data === undefined)
      setError(errorMessage(failure, "Couldn't save the protected files. Try again."));
    else {
      queryClient.setQueryData(READ_DENY_QUERY_KEY, data);
      setText(data.extra.join("\n"));
      setSaved("Protected files saved.");
    }
  }

  return (
    <>
      <div className="space-y-1 text-sm text-muted-foreground">
        <p>Built in:</p>
        {/* V-35: each pattern is one chip that wraps as a whole, never mid-word */}
        <ul className="flex flex-wrap gap-1.5" aria-label="Built-in protected files">
          {built.map((pattern) => (
            <li
              key={pattern}
              className="rounded-md border border-border bg-muted px-1.5 py-0.5 font-mono text-xs break-normal whitespace-nowrap text-foreground"
            >
              {pattern}
            </li>
          ))}
        </ul>
      </div>
      <form className="space-y-2" onSubmit={(event) => void save(event)}>
        <Field label="Your patterns, one per line (a name such as *.secret, or a path such as config/prod/*)">
          {(id) => (
            <textarea
              id={id}
              rows={4}
              className="w-full rounded-md border border-border bg-background p-2 font-mono text-sm"
              value={text}
              onChange={(event) => {
                setText(event.target.value);
              }}
            />
          )}
        </Field>
        <Button type="submit">Save patterns</Button>
      </form>
      <Outcome saved={saved} error={error} />
    </>
  );
}
