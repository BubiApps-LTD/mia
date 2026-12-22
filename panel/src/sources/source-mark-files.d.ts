// SPDX-License-Identifier: AGPL-3.0-only

/** The vendor files of ./marks/ (file name -> bundled URL); empty when the source-marks flag says text. */
declare module "virtual:source-mark-files" {
  const files: Readonly<Record<string, string>>;
  export default files;
}
