import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { HoldButton } from "./hold-button";

describe("HoldButton", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  const setup = () => {
    const onActivate = vi.fn();
    render(
      <HoldButton label="Emergency halt: hold to activate" onActivate={onActivate} holdMs={1000}>
        Halt
      </HoldButton>,
    );
    return { onActivate, button: screen.getByRole("button", { name: /emergency halt/i }) };
  };

  it("does nothing on a plain click or a short press", () => {
    const { onActivate, button } = setup();
    fireEvent.click(button);
    fireEvent.pointerDown(button);
    act(() => void vi.advanceTimersByTime(600));
    fireEvent.pointerUp(button);
    act(() => void vi.advanceTimersByTime(1000));
    expect(onActivate).not.toHaveBeenCalled();
  });

  it("ignores the right and middle mouse buttons", () => {
    const { onActivate, button } = setup();
    fireEvent.pointerDown(button, { button: 2 });
    fireEvent.pointerDown(button, { button: 1 });
    act(() => void vi.advanceTimersByTime(1500));
    expect(onActivate).not.toHaveBeenCalled();
  });

  it("cancels the hold when the window loses focus", () => {
    const { onActivate, button } = setup();
    fireEvent.keyDown(button, { key: " " });
    act(() => void vi.advanceTimersByTime(600));
    act(() => void window.dispatchEvent(new Event("blur")));
    act(() => void vi.advanceTimersByTime(1500));
    expect(onActivate).not.toHaveBeenCalled();
  });

  it("an assistive click opens a confirm step that must be confirmed, and can be cancelled", () => {
    const { onActivate, button } = setup();
    fireEvent.click(button); // no press first: what a screen reader sends
    expect(onActivate).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull();

    fireEvent.click(button);
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(onActivate).toHaveBeenCalledTimes(1);
  });

  it("a click that ends a mouse press does not open the confirm step", () => {
    const { button } = setup();
    fireEvent.pointerDown(button, { button: 0 });
    fireEvent.pointerUp(button);
    fireEvent.click(button);
    expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull();
  });

  it("fires once after the full hold by pointer", () => {
    const { onActivate, button } = setup();
    fireEvent.pointerDown(button);
    act(() => void vi.advanceTimersByTime(1000));
    expect(onActivate).toHaveBeenCalledTimes(1);
  });

  it("fires after holding Space, and cancels when the key is released early", () => {
    const { onActivate, button } = setup();
    fireEvent.keyDown(button, { key: " " });
    act(() => void vi.advanceTimersByTime(500));
    fireEvent.keyUp(button, { key: " " });
    act(() => void vi.advanceTimersByTime(1000));
    expect(onActivate).not.toHaveBeenCalled();

    fireEvent.keyDown(button, { key: " " });
    act(() => void vi.advanceTimersByTime(1000));
    expect(onActivate).toHaveBeenCalledTimes(1);
  });
});
