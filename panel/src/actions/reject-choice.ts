// SPDX-License-Identifier: AGPL-3.0-only

import { type SyntheticEvent, useState } from "react";

import type { RejectCode } from "@/actions/shared";

/** The reject choice of every reject form: one code and optional text; `other` needs text. */
export function useRejectChoice(onReject: (code: RejectCode, text: string) => void) {
  const [code, setCode] = useState<RejectCode>("not_now");
  const [text, setText] = useState("");
  const [missing, setMissing] = useState(false);

  function submit(e: SyntheticEvent) {
    e.preventDefault();
    const trimmed = text.trim();
    const empty = code === "other" && trimmed === "";
    setMissing(empty);
    if (!empty) onReject(code, trimmed);
  }
  return { code, setCode, text, setText, missing, submit };
}
