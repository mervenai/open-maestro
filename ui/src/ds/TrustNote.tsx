import { Icon } from "./Icon";

/** Why/What: the header's locality promise (`.trust-note`), copy from the preview. Test: App test finds the sentence. */
export function TrustNote() {
  return (
    <div className="trust-note">
      <Icon name="lock" size={14} strokeWidth={2} />
      Runs locally with your credentials. Nothing leaves this machine.
    </div>
  );
}
