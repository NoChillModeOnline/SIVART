import { create } from "zustand";
import { ipc } from "../lib/ipc";
import { API_RATE_LIMIT_SECONDS, cooldownFor, refreshText, thisMonth } from "../lib/integrations";
import { reasonText } from "../lib/reasons";
import type { CalendarAccounts, CalendarList, CalendarProviders } from "../lib/types";

export type CalendarsState = { state: "loading" } | { state: "error"; reason: string } | { state: "ready"; list: CalendarList };

interface IntegrationsState {
  open: boolean;
  setOpen: (open: boolean) => void;
  status: CalendarProviders | null;
  accounts: CalendarAccounts | null;
  /** The reason the last refresh failed; the data above is then the last good one, shown as stale. */
  error: string | null;
  address: string | null;
  calendars: Record<string, CalendarsState>;
  /** Per account: the sentence for the last thing done (a refresh outcome or a failure, in words). */
  notes: Record<string, string>;
  /** Per account: when Refresh may be pressed again (epoch ms). */
  coolUntil: Record<string, number>;
  busy: Record<string, boolean>;
  refresh: () => Promise<void>;
  loadCalendars: (accountId: string) => Promise<void>;
  toggleCalendar: (accountId: string, calendarId: string, enabled: boolean) => Promise<void>;
  sync: (accountId: string) => Promise<void>;
  remove: (accountId: string) => Promise<void>;
  addDemo: (label: string) => Promise<void>;
  loadAddress: () => Promise<void>;
}

const reasonOf = (e: unknown): string => (typeof e === "string" ? e : "unreachable");
const newKey = (): string => crypto.randomUUID();

export const useIntegrationsStore = create<IntegrationsState>((set, get) => {
  const note = (accountId: string, text: string) => set((s) => ({ notes: { ...s.notes, [accountId]: text } }));
  const setBusy = (id: string, on: boolean) => set((s) => ({ busy: { ...s.busy, [id]: on } }));
  return {
    open: false,
    setOpen: (open) => set({ open }),
    status: null,
    accounts: null,
    error: null,
    address: null,
    calendars: {},
    notes: {},
    coolUntil: {},
    busy: {},

    refresh: async () => {
      const [status, accounts] = await Promise.allSettled([ipc.integrationsStatus(), ipc.calendarAccounts()]);
      // Each half keeps its last good value when it fails: stale data stays visible and is marked.
      set((s) => ({
        status: status.status === "fulfilled" ? status.value : s.status,
        accounts: accounts.status === "fulfilled" ? accounts.value : s.accounts,
        error:
          status.status === "rejected"
            ? reasonOf(status.reason)
            : accounts.status === "rejected"
              ? reasonOf(accounts.reason)
              : null,
      }));
    },

    loadAddress: async () => {
      try {
        set({ address: await ipc.apiBaseUrl() });
      } catch {
        set({ address: null });
      }
    },

    loadCalendars: async (accountId) => {
      set((s) => ({ calendars: { ...s.calendars, [accountId]: { state: "loading" } } }));
      try {
        const list = await ipc.calendarList(accountId);
        set((s) => ({ calendars: { ...s.calendars, [accountId]: { state: "ready", list } } }));
      } catch (e) {
        set((s) => ({ calendars: { ...s.calendars, [accountId]: { state: "error", reason: reasonOf(e) } } }));
      }
    },

    toggleCalendar: async (accountId, calendarId, enabled) => {
      try {
        const done = await ipc.setCalendarEnabled(accountId, calendarId, enabled);
        set((s) => {
          const current = s.calendars[accountId];
          if (current?.state !== "ready") return {};
          const calendars = current.list.calendars.map((c) => (c.id === done.id ? { ...c, enabled: done.enabled } : c));
          return { calendars: { ...s.calendars, [accountId]: { state: "ready", list: { ...current.list, calendars } } } };
        });
      } catch (e) {
        note(accountId, reasonText(reasonOf(e)));
      }
    },

    sync: async (accountId) => {
      if (get().busy[accountId] === true) return;
      setBusy(accountId, true);
      try {
        // A fresh key for every press: the same press retried is safe, a new press is a new fetch.
        const report = await ipc.refreshCalendarAccount(accountId, thisMonth(), newKey());
        note(accountId, refreshText(report));
        const wait = cooldownFor(report);
        if (wait > 0) set((s) => ({ coolUntil: { ...s.coolUntil, [accountId]: Date.now() + wait * 1000 } }));
        if (get().calendars[accountId] !== undefined) void get().loadCalendars(accountId);
      } catch (e) {
        const reason = reasonOf(e);
        note(accountId, reasonText(reason));
        if (reason === "rate_limited") {
          set((s) => ({ coolUntil: { ...s.coolUntil, [accountId]: Date.now() + API_RATE_LIMIT_SECONDS * 1000 } }));
        }
      } finally {
        setBusy(accountId, false);
        await get().refresh();
      }
    },

    remove: async (accountId) => {
      setBusy(accountId, true);
      try {
        await ipc.removeCalendarAccount(accountId);
      } catch (e) {
        note(accountId, reasonText(reasonOf(e)));
      } finally {
        setBusy(accountId, false);
        await get().refresh();
      }
    },

    addDemo: async (label) => {
      try {
        await ipc.createDemoAccount(label, newKey());
        set({ error: null });
      } catch (e) {
        set({ error: reasonOf(e) });
      }
      await get().refresh();
    },
  };
});
