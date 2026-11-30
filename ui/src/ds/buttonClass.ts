export type ButtonVariant = "default" | "primary" | "accent" | "danger" | "ghost";

export interface ButtonStyleProps {
  variant?: ButtonVariant;
  size?: "md" | "sm";
}

/**
 * Why: links (react-router `<Link>`) and buttons share the `.btn` look.
 * What: builds the class list for a variant and size.
 * Test: buttonClass({variant:"primary", size:"sm"}) → "btn btn--primary btn--sm".
 */
export function buttonClass({ variant = "default", size = "md" }: ButtonStyleProps = {}): string {
  const classes = ["btn"];
  if (variant !== "default") classes.push(`btn--${variant}`);
  if (size === "sm") classes.push("btn--sm");
  return classes.join(" ");
}
