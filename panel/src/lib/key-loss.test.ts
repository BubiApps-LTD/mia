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
 * stand-in `docker`: the Compose container is `<project>-mia-1` (deploy/compose.yaml has no
 * container_name), so `docker exec mia` fails like the real daemon ("No such container: mia").
 */
function runCopyLine(command: string, dir: string): { status: number } {
  const bin = join(dir, "bin");
  execFileSync("mkdir", ["-p", bin]);
  writeFileSync(join(bin, "ssh"), `#!/bin/sh\nshift\nexec sh -c "$*"\n`);
  writeFileSync(
    join(bin, "docker"),
    [
      "#!/bin/sh",
      'if [ "$1" = compose ] && [ "$2" = -p ] && [ "$3" = mia ] && [ "$4" = exec ] && [ "$5" = -T ] && [ "$6" = mia ] && [ "$7" = cat ]; then',
      '  printf "KEYBYTES"; exit 0',
      "fi",
      'echo "Error response from daemon: No such container: mia" >&2; exit 1',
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

describe("copyKeyCommand for a Docker Compose secret (P13 review r1)", () => {
  const dirs: string[] = [];
  const scratch = () => {
    const dir = mkdtempSync(join(tmpdir(), "mia-key-copy-"));
    dirs.push(dir);
    return dir;
  };
  afterEach(() => {
    for (const dir of dirs.splice(0)) rmSync(dir, { recursive: true, force: true });
  });

  it("reads the key through the Compose service, not a container named `mia`", () => {
    const command = copyKeyCommand("/run/secrets/mia_master_key");
    expect(command).not.toContain("docker exec mia");
    expect(command).toContain("docker compose -p mia exec -T mia cat /run/secrets/mia_master_key");
    const dir = scratch();
    expect(runCopyLine(command, dir).status).toBe(0);
    expect(readFileSync(join(dir, "mia_master_key"), "utf8")).toBe("KEYBYTES");
  });

  it("reads a key from the key volume through the container too (P21.01)", () => {
    // /keys exists only inside the container (a named volume), so a `scp` of that path finds nothing.
    const command = copyKeyCommand("/keys/mia_master_key");
    expect(command).not.toContain("scp ");
    expect(command).toContain("docker compose -p mia exec -T mia cat /keys/mia_master_key");
    const dir = scratch();
    expect(runCopyLine(command, dir).status).toBe(0);
    expect(readFileSync(join(dir, "mia_master_key"), "utf8")).toBe("KEYBYTES");
  });

  it("leaves no empty key file behind when the remote read fails", () => {
    // A wrong project name (or an unreachable server) must not look like a finished backup.
    const command = copyKeyCommand("/run/secrets/mia_master_key").replace("-p mia ", "-p other ");
    const dir = scratch();
    expect(runCopyLine(command, dir).status).not.toBe(0);
    expect(existsSync(join(dir, "mia_master_key"))).toBe(false);
  });

  it("keeps an existing read-only backup when the copy fails (P13 review r2)", () => {
    // A finished backup is often chmod 0400; a failed copy must neither delete nor truncate it.
    const command = copyKeyCommand("/run/secrets/mia_master_key").replace("-p mia ", "-p other ");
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

  it("keeps quoting for a secret name a shell would split", () => {
    const dir = scratch();
    expect(runCopyLine(copyKeyCommand("/run/secrets/my key"), dir).status).toBe(0);
    expect(readFileSync(join(dir, "my key"), "utf8")).toBe("KEYBYTES");
  });
});
