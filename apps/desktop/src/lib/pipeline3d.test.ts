import { describe, expect, it } from "vitest";
import {
  edgeActive, lerp3, packetPhase, packetPosition, pulseScale, stagePositions, statusLook,
} from "./pipeline3d";
import type { NodeStatus } from "./types";

describe("stagePositions", () => {
  it("gives one position per stage, centred vertically, top stage first", () => {
    const p = stagePositions(4, 1.2);
    expect(p).toHaveLength(4);
    expect(p[0]?.y).toBeCloseTo(1.8);
    expect(p[3]?.y).toBeCloseTo(-1.8);
    expect(p.reduce((sum, v) => sum + v.y, 0)).toBeCloseTo(0); // centred
    expect(new Set(p.map((v) => v.y)).size).toBe(4); // evenly spaced, none overlapping
  });

  it("curves in depth so the column is not flat", () => {
    const zs = stagePositions(4).map((v) => v.z);
    expect(Math.max(...zs) - Math.min(...zs)).toBeGreaterThan(0.3);
  });
});

describe("statusLook", () => {
  const all: NodeStatus[] = ["idle", "queued", "running", "blocked_for_approval", "completed", "failed", "not_reported"];

  it("has a look for every status, with sane ranges", () => {
    for (const s of all) {
      const l = statusLook(s);
      expect(l.emissive).toBeGreaterThanOrEqual(0);
      expect(l.emissive).toBeLessThanOrEqual(1);
      expect(l.opacity).toBeGreaterThan(0);
      expect(l.pulseAmp).toBeLessThan(0.2); // a pulse never makes the stage jump
    }
  });

  it("makes running the brightest and idle the dimmest, failures crimson, waiting violet", () => {
    expect(statusLook("running").emissive).toBeGreaterThan(statusLook("completed").emissive);
    expect(statusLook("completed").emissive).toBeGreaterThan(statusLook("idle").emissive);
    expect(statusLook("failed").tone).toBe("fault");
    expect(statusLook("blocked_for_approval").tone).toBe("planner");
    expect(statusLook("running").tone).toBe("stage");
  });

  it("makes a queued stage dimmer than a running one and a not-reported one as dim as idle", () => {
    // Waiting for a worker must never look like work, and a stage nobody reports must never look done.
    expect(statusLook("queued").emissive).toBeLessThan(statusLook("completed").emissive);
    expect(statusLook("queued").emissive).toBeGreaterThan(statusLook("idle").emissive);
    expect(statusLook("not_reported").emissive).toBeLessThanOrEqual(statusLook("idle").emissive);
    expect(statusLook("not_reported").pulseHz).toBe(0);
  });

  it("pulses only the states that are live", () => {
    expect(statusLook("idle").pulseHz).toBe(0);
    expect(statusLook("completed").pulseHz).toBe(0);
    expect(statusLook("running").pulseHz).toBeGreaterThan(0);
    expect(statusLook("failed").pulseHz).toBeGreaterThan(statusLook("running").pulseHz); // urgent
  });
});

describe("pulseScale", () => {
  it("is exactly 1 when steady and swings within the amplitude when pulsing", () => {
    expect(pulseScale(statusLook("idle"), 3.3)).toBe(1);
    const look = statusLook("running");
    for (let t = 0; t < 3; t += 0.1) {
      expect(Math.abs(pulseScale(look, t) - 1)).toBeLessThanOrEqual(look.pulseAmp + 1e-9);
    }
  });
});

describe("edges and packets", () => {
  it("data flows only out of a running stage", () => {
    expect(edgeActive("running")).toBe(true);
    for (const s of ["idle", "queued", "not_reported", "completed", "failed", "blocked_for_approval"] as const) expect(edgeActive(s)).toBe(false);
  });

  it("spaces packets evenly around the loop and wraps", () => {
    const phases = [0, 1, 2].map((i) => packetPhase(0, i, 3));
    expect(phases[0]).toBeCloseTo(0);
    expect(phases[1]).toBeCloseTo(1 / 3);
    expect(phases[2]).toBeCloseTo(2 / 3);
    expect(packetPhase(1.8, 0, 3, 1.8)).toBeCloseTo(0); // a full period later: back to the start
    expect(packetPhase(-0.5, 0, 3)).toBeGreaterThanOrEqual(0); // negative time still wraps into 0..1
  });

  it("moves a packet from one stage to the next, easing at both ends", () => {
    const a = { x: 0, y: 2, z: 0 };
    const b = { x: 0, y: 0, z: 1 };
    expect(packetPosition(a, b, 0)).toEqual(a);
    expect(packetPosition(a, b, 1)).toEqual(b);
    const mid = packetPosition(a, b, 0.5);
    expect(mid.y).toBeCloseTo(1);
    // eased: a quarter of the way along in time is less than a quarter of the way in space
    expect(packetPosition(a, b, 0.25).y).toBeGreaterThan(1.5);
    expect(lerp3(a, b, 0.5).z).toBeCloseTo(0.5);
  });
});
