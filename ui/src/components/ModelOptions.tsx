import type { ConsoleDefault, ModelInfo } from "../api/runTypes";
import { CONSOLE_DEFAULT, consoleDefaultLabel } from "../lib/runs";

/**
 * Why: MAE-214 AC2: the pickers listed every catalogue model, available or
 * not, in one list; Launch and Ask built the same options twice.
 * What: the `<option>`s of a model select: the console default first, the
 * models this console can run, then an "unavailable on this console" group of
 * disabled options (a model listed without `available` counts as available).
 * Test: Launch.test unavailable group; Ask.test model choice.
 */
export function ModelOptions({ models, consoleDefault }: { models: ModelInfo[]; consoleDefault: ConsoleDefault }) {
  const unavailable = models.filter((m) => m.available === false);
  return (
    <>
      <option value={CONSOLE_DEFAULT}>{consoleDefaultLabel(consoleDefault)}</option>
      {models
        .filter((m) => m.available !== false)
        .map((m) => (
          <option key={m.id} value={m.id}>
            {m.id}
          </option>
        ))}
      {unavailable.length > 0 && (
        <optgroup label="unavailable on this console">
          {unavailable.map((m) => (
            <option key={m.id} value={m.id} disabled>
              {m.id}
            </option>
          ))}
        </optgroup>
      )}
    </>
  );
}
