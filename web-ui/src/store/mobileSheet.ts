import { create } from "zustand";

/**
 * Which dock is open as a sheet over the room on phones: one at a time, none
 * at first. Docks on larger screens keep their own state (ui/DockPanel.tsx).
 */
type State = {
  sheet: "left" | "right" | null;
  setSheet: (sheet: State["sheet"]) => void;
};

export const useMobileSheet = create<State>()((set) => ({
  sheet: null,
  setSheet: (sheet) => set({ sheet }),
}));

/** Shows the room, e.g. after something was placed in it. No effect on larger screens. */
export function closeMobileSheet() {
  useMobileSheet.getState().setSheet(null);
}
