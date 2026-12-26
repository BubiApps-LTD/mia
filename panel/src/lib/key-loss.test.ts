// SPDX-License-Identifier: AGPL-3.0-only

import { execFileSync } from "node:child_process";
import {
  chmodSync,
  existsSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";

import { copyKeyCommand } from "@/lib/key-loss";

/**
 * Runs the copy line on "your computer" with a stand-in `ssh` that runs the remote command through a
 * stand-in `docker`: both install paths name the container `mia` (deploy/compose.yaml sets
 * `container_name: mia`, P20.03; the one-line `docker run` uses `--name mia`), so only
 * `docker exec mia cat` answers; any other container name fails like the real daemon (P21.10).
 */
function runCopyLine(command: string, dir: string): { status: number } {
  const bin = join(dir, "bin");
  execFileSync("mkdir", ["-p", bin]);
  writeFileSync(join(bin, "ssh"), `#!/bin/sh\nshift\nexec sh -c "$*"\n`);
  writeFileSync(
    join(bin, "docker"),
    [
      "#!/bin/sh",
      'if [ "$1" = exec ] && [ "$2" = mia ] && [ "$3" = cat ]; then',
      '  printf "KEYBYTES"; exit 0',
      "fi",
      'echo "Error response from daemon: No such container: $2" >&2; exit 1',
      "",
    ].join("\n"),
  );
  chmodSync(join(bin, "ssh"), 0o755);
  chmodSync(join(bin, "docker"), 0o755);
  try {
    execFileSync("sh", ["-c", command], {
      cwd: dir,
      env: { PATH: `${bin}:/usr/bin:/bin` },
      stdio: "pipe",
    });
    return { status: 0 };
  } catch (error) {
    return { status: (error as { status: number }).status };
  }
}

describe("copyKeyCommand for a key inside the container (P13 review r1, P21.10)", () => {
  const dirs: string[] = [];
  const scratch = () => {
    const dir = mkdtempSync(join(tmpdir(), "mia-key-copy-"));
    dirs.push(dir);
    return dir;
  };
  afterEach(() => {
    for (const dir of dirs.splice(0)) rmSync(dir, { recursive: true, force: true });
  });

  it("reads a Compose secret through the container named `mia` (P21.10)", () => {
    const command = copyKeyCommand("/run/secrets/mia_master_key");
    expect(command).not.toContain("docker compose");
    expect(command).toContain("docker exec mia cat /run/secrets/mia_master_key");
    const dir = scratch();
    expect(runCopyLine(command, dir).status).toBe(0);
    expect(readFileSync(join(dir, "mia_master_key"), "utf8")).toBe("KEYBYTES");
  });

  it("reads a key from the key volume of the one-line docker run (P21.01, P21.10)", () => {
    // /keys exists only inside the container (a named volume), so a `scp` of that path finds nothing;
    // the one-liner has no Compose project, so a `docker compose -p mia exec` finds no service either.
    const command = copyKeyCommand("/keys/mia_master_key");
    expect(command).not.toContain("scp ");
    expect(command).not.toContain("docker compose");
    expect(command).toContain("docker exec mia cat /keys/mia_master_key");
    const dir = scratch();
    expect(runCopyLine(command, dir).status).toBe(0);
    expect(readFileSync(join(dir, "mia_master_key"), "utf8")).toBe("KEYBYTES");
  });

  it("leaves no empty key file behind when the remote read fails", () => {
    // A wrong container name (or an unreachable server) must not look like a finished backup.
    const command = copyKeyCommand("/run/secrets/mia_master_key").replace(
      "docker exec mia ",
      "docker exec other ",
    );
    expect(command).toContain("docker exec other cat");
    const dir = scratch();
    expect(runCopyLine(command, dir).status).not.toBe(0);
    expect(existsSync(join(dir, "mia_master_key"))).toBe(false);
  });

  it("keeps an existing read-only backup when the copy fails (P13 review r2)", () => {
    // A finished backup is often chmod 0400; a failed copy must neither delete nor truncate it.
    const command = copyKeyCommand("/run/secrets/mia_master_key").replace(
      "docker exec mia ",
      "docker exec other ",
    );
    expect(command).toContain("docker exec other cat");
    const dir = scratch();
    const backup = join(dir, "mia_master_key");
    writeFileSync(backup, "OLDKEY");
    chmodSync(backup, 0o400);
    expect(runCopyLine(command, dir).status).not.toBe(0);
    expect(readFileSync(backup, "utf8")).toBe("OLDKEY");
    expect(readdirSync(dir).sort()).toEqual(["bin", "mia_master_key"]);
  });

  it("replaces an existing read-only backup only after a successful copy (P13 review r2)", () => {
    const dir = scratch();
    const backup = join(dir, "mia_master_key");
    writeFileSync(backup, "OLDKEY");
    chmodSync(backup, 0o400);
    expect(runCopyLine(copyKeyCommand("/run/secrets/mia_master_key"), dir).status).toBe(0);
    expect(readFileSync(backup, "utf8")).toBe("KEYBYTES");
    expect(readdirSync(dir).sort()).toEqual(["bin", "mia_master_key"]);
  });

  it("still gives scp for a key file on the host", () => {
    expect(copyKeyCommand("/data/mia_master_key")).toBe(
      "scp you@your-server:/data/mia_master_key ./mia_master_key",
    );
  });

  it("keeps quoting for a secret name a shell would split", () => {
    const dir = scratch();
    expect(runCopyLine(copyKeyCommand("/run/secrets/my key"), dir).status).toBe(0);
    expect(readFileSync(join(dir, "my key"), "utf8")).toBe("KEYBYTES");
  });
});
