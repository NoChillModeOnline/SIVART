import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { usePerfStore } from "./perf";
import { tiltFor, useTilt } from "./useTilt";

// Tilt is a Full-effects feature; the app default is Balanced.
beforeEach(() => usePerfStore.setState({ effects: "full", autoBattery: false }));

const rect = { left: 100, top: 50, width: 200, height: 100 };

describe("tiltFor", () => {
  it("is flat at the centre and leans toward the pointer at the edges", () => {
    expect(tiltFor(200, 100, rect, 10)).toEqual({ rx: 0, ry: 0, mx: 50, my: 50 });
    // right edge: turns about the vertical axis; top edge: tips the top away
    expect(tiltFor(300, 100, rect, 10)).toMatchObject({ ry: 10, rx: 0, mx: 100 });
    expect(tiltFor(200, 50, rect, 10)).toMatchObject({ rx: 10, ry: 0, my: 0 });
    expect(tiltFor(100, 150, rect, 10)).toMatchObject({ rx: -10, ry: -10 });
  });

  it("never exceeds the limit, even for a pointer far outside the box", () => {
    const t = tiltFor(9999, -9999, rect, 8);
    expect(Math.abs(t.rx)).toBeLessThanOrEqual(8);
    expect(Math.abs(t.ry)).toBeLessThanOrEqual(8);
    expect(t.mx).toBeLessThanOrEqual(100);
    expect(t.my).toBeGreaterThanOrEqual(0);
  });

  it("survives a collapsed box", () => {
    expect(tiltFor(5, 5, { left: 0, top: 0, width: 0, height: 0 }, 10)).toEqual({ rx: 0, ry: 0, mx: 50, my: 50 });
  });
});

function Card() {
  const tilt = useTilt<HTMLDivElement>(10);
  return (
    <div
      data-testid="card"
      className="tilt"
      ref={tilt.ref}
      onPointerMove={tilt.onPointerMove}
      onPointerLeave={tilt.onPointerLeave}
    />
  );
}

describe("useTilt", () => {
  beforeEach(() => {
    vi.stubGlobal("requestAnimationFrame", (fn: FrameRequestCallback) => {
      fn(0);
      return 1;
    });
    vi.stubGlobal("cancelAnimationFrame", () => undefined);
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({
      ...rect, right: 300, bottom: 150, x: 100, y: 50, toJSON: () => ({}),
    } as DOMRect);
    window.matchMedia = ((q: string) => ({ matches: false, media: q })) as never;
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("writes the CSS variables on move and clears them on leave", () => {
    render(<Card />);
    const card = screen.getByTestId("card");
    fireEvent.pointerMove(card, { clientX: 300, clientY: 100 });
    expect(card.style.getPropertyValue("--ry")).toBe("10deg");
    expect(card.style.getPropertyValue("--mx")).toBe("100%");
    expect(card.dataset.tilting).toBe("1");
    fireEvent.pointerLeave(card);
    expect(card.style.getPropertyValue("--ry")).toBe("");
    expect(card.dataset.tilting).toBeUndefined();
  });

  it("does nothing when the OS asks for reduced motion", () => {
    window.matchMedia = ((q: string) => ({ matches: q.includes("reduce"), media: q })) as never;
    render(<Card />);
    const card = screen.getByTestId("card");
    fireEvent.pointerMove(card, { clientX: 300, clientY: 100 });
    expect(card.style.getPropertyValue("--ry")).toBe("");
    expect(card.dataset.tilting).toBeUndefined();
  });
});
