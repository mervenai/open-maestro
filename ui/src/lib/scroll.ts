/** Pixels from the bottom that still count as "at the bottom" (the preview uses 30). */
export const STICK_THRESHOLD = 30;

/**
 * Why: new log lines should follow the tail only while the operator is
 * reading the tail; scrolling up to read must not be yanked back down.
 * What: true when the scroll position is within `threshold` px of the end.
 * Test: {scrollTop: 600, clientHeight: 380, scrollHeight: 1000} → true;
 * scrollTop 100 → false.
 */
export function isNearBottom(el: Pick<HTMLElement, "scrollTop" | "clientHeight" | "scrollHeight">, threshold = STICK_THRESHOLD): boolean {
  return el.scrollTop + el.clientHeight >= el.scrollHeight - threshold;
}
