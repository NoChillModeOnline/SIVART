import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// jsdom has no canvas. The starfield treats "no 2D context" as "draw nothing", so say so quietly
// instead of letting jsdom print a "not implemented" warning for every render.
HTMLCanvasElement.prototype.getContext = (() => null) as never;

afterEach(() => cleanup());
