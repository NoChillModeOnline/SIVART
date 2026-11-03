import { useEffect } from "react";
import { useIdleWatcher } from "./idle";
import { applyEffects, usePerfStore } from "./perf";

/** The slice of the Battery Status API this uses. TypeScript's DOM types do not include it. */
interface BatteryLike {
  charging: boolean;
  addEventListener(type: "chargingchange", listener: () => void): void;
  removeEventListener(type: "chargingchange", listener: () => void): void;
}
type NavigatorWithBattery = Navigator & { getBattery?: () => Promise<BatteryLike> };

/**
 * Keeps the root element's data-fx in step with the performance settings, learns whether the machine
 * is on battery (so "full" can drop to "balanced"), and watches window idleness. Mount once.
 */
export function usePerformance(): void {
  useIdleWatcher();

  useEffect(() => {
    applyEffects();
    return usePerfStore.subscribe(() => applyEffects());
  }, []);

  useEffect(() => {
    const nav = navigator as NavigatorWithBattery;
    if (typeof nav.getBattery !== "function") return; // the browser cannot say: assume mains power
    let battery: BatteryLike | null = null;
    let cancelled = false;
    const update = () => {
      if (battery !== null) usePerfStore.getState().setOnBattery(!battery.charging);
    };
    nav
      .getBattery()
      .then((b) => {
        if (cancelled) return;
        battery = b;
        update();
        b.addEventListener("chargingchange", update);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
      battery?.removeEventListener("chargingchange", update);
    };
  }, []);
}
