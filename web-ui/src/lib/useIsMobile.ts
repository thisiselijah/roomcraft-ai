import { useSyncExternalStore } from "react";

/** Phones, upright or sideways. Must match the `mobile` variant in app/globals.css. */
const QUERY = "(max-width: 767px), (pointer: coarse) and (max-height: 500px)";

function subscribe(onChange: () => void) {
  const query = window.matchMedia(QUERY);
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
}

/** Whether the phone layout is in use (false while rendering on the server). */
export function useIsMobile(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => window.matchMedia(QUERY).matches,
    () => false,
  );
}
