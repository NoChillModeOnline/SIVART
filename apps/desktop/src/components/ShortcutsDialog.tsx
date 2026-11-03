import * as Dialog from "@radix-ui/react-dialog";
import { SHORTCUTS } from "../lib/panes";
import { useUiStore } from "../store/useUiStore";

export function ShortcutsDialog() {
  const open = useUiStore((s) => s.shortcutsOpen);
  const setOpen = useUiStore((s) => s.setShortcutsOpen);
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[1000] backdrop-blur-[3px] bg-black/70" />
        <Dialog.Content className="pop-in fixed z-[1001] top-1/2 left-1/2 w-[28rem] max-w-[92vw] -translate-x-1/2 -translate-y-1/2 rounded-lg border border-line bg-pane p-4 shadow-2xl">
          <Dialog.Title className="text-sm font-semibold">Keyboard shortcuts</Dialog.Title>
          <Dialog.Description className="sr-only">Keys that work anywhere in the app.</Dialog.Description>
          <dl className="mt-3 space-y-2 text-xs">
            {SHORTCUTS.map((s) => (
              <div key={s.keys} className="flex items-baseline justify-between gap-4">
                <dt className="shrink-0 whitespace-nowrap rounded border border-line bg-canvas px-1.5 py-0.5 font-mono">{s.keys}</dt>
                <dd className="text-right text-zinc-400">{s.does}</dd>
              </div>
            ))}
          </dl>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
