// SPDX-License-Identifier: AGPL-3.0-only

import { useState } from "react";

import type { SetupState } from "@/api/client";
import { Button } from "@/components/ui/button";
import { CodeBlock } from "@/mcp/connect-tab";
import { HEALTH_QUESTION } from "@/setup/steps";

type StarterQuestion = SetupState["starter_questions"][number];

const NEEDS: Record<StarterQuestion["needs"], string> = {
  all_projects: "needs a token for all projects",
  project: "needs a token for its project",
};

/**
 * P22.08: the demo's starter questions from `GET /api/setup` (the list `mia demo` prints and `setup_status`
 * returns), each with its own copy button and the token it needs. An empty list falls back to the health
 * question, so the owner always has something to ask.
 */
export function StarterQuestions({ questions }: { questions: SetupState["starter_questions"] }) {
  const [copied, setCopied] = useState(false);
  if (questions.length === 0) {
    return <CodeBlock code={{ label: "Ask your agent", text: HEALTH_QUESTION }} />;
  }
  return (
    <div className="space-y-2">
      <h2 id="starter-questions" className="text-sm font-medium">
        Ask your agent
      </h2>
      <ul aria-labelledby="starter-questions" className="space-y-2">
        {questions.map((question) => (
          <li
            key={question.text}
            className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border p-2"
          >
            <span className="space-y-0.5">
              <q className="block font-mono text-sm before:content-none after:content-none">
                {question.text}
              </q>
              <span className="block text-xs text-muted-foreground">{NEEDS[question.needs]}</span>
            </span>
            <Button
              size="sm"
              variant="outline"
              aria-label={`Copy: ${question.text}`}
              onClick={() => {
                void navigator.clipboard.writeText(question.text).then(() => {
                  setCopied(true);
                });
              }}
            >
              Copy
            </Button>
          </li>
        ))}
      </ul>
      <span role="status" className="sr-only">
        {copied ? "Question copied" : ""}
      </span>
    </div>
  );
}
