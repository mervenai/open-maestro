import type { ButtonHTMLAttributes } from "react";
import { buttonClass, type ButtonStyleProps } from "./buttonClass";

/**
 * Why/What: the preview's `.btn` as a native button, `type="button"` by
 * default so it never submits a form by accident.
 * Test: NotInitialized test asserts the disabled Initialize button.
 */
export function Button({
  variant,
  size,
  className,
  type = "button",
  ...rest
}: ButtonStyleProps & ButtonHTMLAttributes<HTMLButtonElement>) {
  const cls = className ? `${buttonClass({ variant, size })} ${className}` : buttonClass({ variant, size });
  return <button type={type} className={cls} {...rest} />;
}
