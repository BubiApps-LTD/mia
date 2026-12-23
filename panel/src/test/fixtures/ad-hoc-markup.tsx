// SPDX-License-Identifier: AGPL-3.0-only

// The markup the X-42 lint rule refuses (P24.08): kit-markup.test.ts lints this file on purpose and
// expects one error per case. Never imported; eslint.config.js ignores it in the normal run.

import { Empty, EmptyTitle } from "@/components/ui/empty";

export function AdHocTable() {
  return (
    <table>
      <tbody>
        <tr>
          <td>Cell</td>
        </tr>
      </tbody>
    </table>
  );
}

export function AdHocEmpty() {
  return (
    <Empty>
      <EmptyTitle>Nothing here</EmptyTitle>
    </Empty>
  );
}

export function DashedBox() {
  return <p className="rounded-lg border border-dashed p-6">Nothing waits for you.</p>;
}

export function NoYetParagraph() {
  return <p className="text-sm">No apps yet.</p>;
}

export function Allowed() {
  return (
    <figure className="border border-dashed">
      <figcaption>Text from an agent</figcaption>
    </figure>
  );
}
