// SPDX-License-Identifier: AGPL-3.0-only

import { type SyntheticEvent, useState } from "react";

import type { RejectCode } from "@/actions/shared";

/**
 * The reject choice of every reject form: one code and optional text; `other` needs text. No code is
 * preselected (P24.52): submitting before the user picks one shows "Pick a reason." and sends nothing.
 */
export function useRejectChoice(onReject: (code: RejectCode, text: string) => void) {
  const [code, setCode] = useState<RejectCode | null>(null);
  const [text, setText] = useState("");
  const [missing, setMissing] = useState(false);
  const [unpicked, setUnpicked] = useState(false);

  function submit(e: SyntheticEvent) {
    e.preventDefault();
    const trimmed = text.trim();
    setUnpicked(code === null);
    const empty = code === "other" && trimmed === "";
    setMissing(empty);
    if (code !== null && !empty) onReject(code, trimmed);
  }
  return { code, setCode, text, setText, missing, unpicked, submit };
}
