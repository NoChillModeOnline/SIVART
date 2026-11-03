import { render } from "@testing-library/react";
import { Position } from "@xyflow/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StreamEdge } from "../components/pipeline/PipelineCanvas";
import { makeStars, project, stepStars, visible, type Star } from "./starfield";
import { unitFor } from "./useParallax";

const seeded = (seed = 1): (() => number) => {
  let s = seed;
  return () => {
    s = (s * 16807) % 2147483647;
    return s / 2147483647;
  };
};

describe("starfield", () => {
  it("makes the requested number of stars, all inside the field and in front of the near plane", () => {
    const stars = makeStars(200, seeded());
    expect(stars).toHaveLength(200);
    for (const s of stars) {
      expect(s.x).toBeGreaterThanOrEqual(-1);
      expect(s.x).toBeLessThanOrEqual(1);
      expect(s.z).toBeGreaterThan(0.03);
      expect(s.z).toBeLessThanOrEqual(1);
    }
    expect(new Set(stars.map((s) => s.tint)).size).toBeGreaterThan(1); // a mix of tints
  });

  it("moves stars toward the viewer and respawns the ones that pass it at the far plane", () => {
    const stars: Star[] = [
      { x: 0.2, y: 0.2, z: 0.5, tint: "text" },
      { x: 0.1, y: 0.1, z: 0.05, tint: "text" },
    ];
    stepStars(stars, 0.1, 1, seeded()); // 0.1 s at 1 depth-unit per second
    expect(stars[0]?.z).toBeCloseTo(0.4);
    expect(stars[1]?.z).toBe(1); // passed the near plane: back to the far one
  });

  it("clamps a long stall so the field never jumps", () => {
    const stars: Star[] = [{ x: 0, y: 0, z: 0.9, tint: "text" }];
    stepStars(stars, 60, 1, seeded()); // a minute asleep counts as 0.1 s
    expect(stars[0]?.z).toBeCloseTo(0.8);
  });

  it("projects with perspective: nearer stars are bigger, brighter and drift further from the centre", () => {
    const far = project({ x: 0.5, y: 0, z: 0.9, tint: "text" }, 1000, 600, 0, 0);
    const near = project({ x: 0.5, y: 0, z: 0.2, tint: "text" }, 1000, 600, 0, 0);
    expect(near.radius).toBeGreaterThan(far.radius);
    expect(near.alpha).toBeGreaterThan(far.alpha);
    expect(near.x - 500).toBeGreaterThan(far.x - 500);
  });

  it("shifts nearer stars more than far ones when the pointer moves (parallax)", () => {
    const shift = (z: number) => {
      const a = project({ x: 0, y: 0, z, tint: "text" }, 1000, 600, -1, 0).x;
      const b = project({ x: 0, y: 0, z, tint: "text" }, 1000, 600, 1, 0).x;
      return b - a;
    };
    expect(shift(0.2)).toBeGreaterThan(shift(0.9));
  });

  it("skips stars that are off the canvas or invisible", () => {
    const onScreen = { x: 500, y: 300, radius: 1, alpha: 0.5 };
    expect(visible(onScreen, 1000, 600)).toBe(true);
    expect(visible({ ...onScreen, x: -50 }, 1000, 600)).toBe(false);
    expect(visible({ ...onScreen, alpha: 0 }, 1000, 600)).toBe(false);
  });
});

describe("unitFor (pointer to parallax)", () => {
  it("is 0,0 at the centre and ±1 at the corners, and never outside", () => {
    expect(unitFor(500, 300, 1000, 600)).toEqual({ px: 0, py: 0 });
    expect(unitFor(0, 0, 1000, 600)).toEqual({ px: -1, py: -1 });
    expect(unitFor(1000, 600, 1000, 600)).toEqual({ px: 1, py: 1 });
    expect(unitFor(5000, -5000, 1000, 600)).toEqual({ px: 1, py: -1 });
    expect(unitFor(10, 10, 0, 0)).toEqual({ px: 0, py: 0 });
  });
});

describe("pipeline data packets", () => {
  afterEach(() => vi.restoreAllMocks());

  const edgeProps = (flowing: boolean) =>
    ({
      id: "scanner->planner",
      source: "scanner",
      target: "planner",
      sourceX: 0, sourceY: 0, targetX: 100, targetY: 160,
      sourcePosition: Position.Bottom, targetPosition: Position.Top,
      data: { flowing },
    }) as unknown as Parameters<typeof StreamEdge>[0];

  const draw = (flowing: boolean) =>
    render(
      <svg>
        <StreamEdge {...edgeProps(flowing)} />
      </svg>,
    );

  it("sends glowing packets along an edge only while data flows out of it", () => {
    window.matchMedia = ((q: string) => ({ matches: false, media: q })) as never;
    expect(draw(true).container.querySelectorAll('[data-testid="edge-packet"]')).toHaveLength(3);
    expect(draw(false).container.querySelectorAll('[data-testid="edge-packet"]')).toHaveLength(0);
  });

  it("draws no packets when the OS asks for reduced motion", () => {
    window.matchMedia = ((q: string) => ({ matches: q.includes("reduce"), media: q })) as never;
    expect(draw(true).container.querySelectorAll('[data-testid="edge-packet"]')).toHaveLength(0);
  });
});
