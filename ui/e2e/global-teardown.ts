/**
 * Playwright globalTeardown: Ctrl+C for the shared console. Sends SIGINT to
 * its process group, waits for a clean exit and asserts the demo deleted its
 * temporary project directory (design §9).
 */
import { existsSync, readFileSync } from "node:fs";
import { stopConsole, type ConsoleHandle } from "./console";
import { GLOBAL_KEY, GLOBAL_STATE, type GlobalConsoleState } from "./global-setup";

export default async function globalTeardown(): Promise<void> {
  const handle = (globalThis as Record<symbol, ConsoleHandle | undefined>)[GLOBAL_KEY];
  if (!handle || !existsSync(GLOBAL_STATE)) return; // setup failed before the console started
  const state = JSON.parse(readFileSync(GLOBAL_STATE, "utf8")) as GlobalConsoleState;
  const code = await stopConsole(handle);
  if (code !== 0) throw new Error(`console exited with ${String(code)} after SIGINT (log: ${state.logFile})`);
  if (existsSync(state.tempDir)) throw new Error(`demo temp dir still exists after SIGINT: ${state.tempDir}`);
}
