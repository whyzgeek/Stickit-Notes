// stickit-notes for OpenCode: add your lesson triggers to every session.
//
// The OpenCode counterpart of the Claude Code SessionStart hook (hooks/hooks.json).
// It runs `stickit hook session-start` with {"cwd": <project dir>} on stdin and adds the
// returned trigger lines as system text on every model call, through the V2 plugin API
// (`export default { id, setup(ctx) }` and `ctx.session.hook("context", ...)`).
//
// - The list is re-read every 60 s, so lessons saved with the harvest skill show up
//   without restarting OpenCode.
// - It never breaks a session: if the CLI is missing or fails, nothing is added and the
//   error goes to the store's log via the CLI, or to stderr once.
// - Not ported: the one-time reminder to run /harvest at the end of a long session.
//
// The CLI is found as $STICKIT_BIN, else `stickit` on PATH, else ~/.local/bin/stickit
// (where pipx and `uv tool` put it; OpenCode started from a desktop launcher may not have
// that folder on PATH).

import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

const REFRESH_MS = 60_000;
const TIMEOUT_MS = 10_000;

function findCli() {
  if (process.env.STICKIT_BIN) return process.env.STICKIT_BIN;
  for (const dir of (process.env.PATH || "").split(":")) {
    if (dir && existsSync(join(dir, "stickit"))) return join(dir, "stickit");
  }
  const local = join(homedir(), ".local", "bin", "stickit");
  return existsSync(local) ? local : "stickit";
}

let warned = false;
function warnOnce(message) {
  if (warned) return;
  warned = true;
  process.stderr.write(`stickit-notes: ${message}\n`);
}

// Resolves to the trigger text ("" when there is nothing to add) or null on failure.
// Not exported: OpenCode may treat any exported function as a plugin.
function loadTriggers(cwd, cli = findCli()) {
  return new Promise((resolve) => {
    let child;
    try {
      child = execFile(cli, ["hook", "session-start"], { cwd, timeout: TIMEOUT_MS }, (err, stdout) => {
        if (err) {
          warnOnce(`could not run ${cli}: ${String(err.message || err).split("\n")[0]}`);
          return resolve(null);
        }
        if (!stdout.trim()) return resolve("");
        try {
          const text = JSON.parse(stdout)?.hookSpecificOutput?.additionalContext;
          resolve(typeof text === "string" ? text.trim() : "");
        } catch {
          warnOnce("unexpected output from `stickit hook session-start`");
          resolve(null);
        }
      });
    } catch (err) {
      warnOnce(`could not run ${cli}: ${err.message}`);
      return resolve(null);
    }
    child.stdin?.on("error", () => {});
    child.stdin?.end(JSON.stringify({ cwd, session_id: "opencode" }));
  });
}

export default {
  id: "stickit-notes",
  async setup(ctx) {
    const cwd = ctx?.location?.directory || process.cwd();
    const disposables = [];
    let triggers = "";

    const refresh = async () => {
      const text = await loadTriggers(cwd);
      if (text !== null) triggers = text; // keep the last good list on failure
    };
    await refresh();
    const timer = setInterval(() => void refresh(), REFRESH_MS);
    timer.unref?.();

    try {
      const reg = await ctx.session.hook("context", (event) => {
        if (triggers) event?.system?.push?.({ type: "text", text: triggers });
      });
      if (reg?.dispose) disposables.push(reg);
    } catch (err) {
      warnOnce(`could not register the context hook: ${err.message}`);
    }

    return () => {
      clearInterval(timer);
      for (const d of disposables) {
        try {
          void d.dispose();
        } catch {}
      }
    };
  },
};
