import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { useConnectionStore } from "../store/useConnectionStore";
import { ConnectionBanner } from "./ConnectionBanner";

afterEach(() => act(() => useConnectionStore.getState().setStatus("disconnected")));

describe("ConnectionBanner", () => {
  it("says nothing is live when disconnected", () => {
    act(() => useConnectionStore.getState().setStatus("disconnected", "unreachable"));
    render(<ConnectionBanner />);
    const banner = screen.getByTestId("connection-banner");
    expect(banner).toHaveTextContent("Not connected");
    expect(banner).toHaveTextContent("Nothing below is live");
    expect(screen.getByRole("button", { name: "Connect" })).toBeInTheDocument();
  });

  it("says it is retrying when reconnecting, with no Connect button", () => {
    act(() => useConnectionStore.getState().setStatus("reconnecting", "unreachable"));
    render(<ConnectionBanner />);
    expect(screen.getByTestId("connection-banner")).toHaveTextContent("keeps retrying");
    expect(screen.queryByRole("button", { name: "Connect" })).toBeNull();
  });

  it("renders nothing when connected", () => {
    act(() => useConnectionStore.getState().setStatus("connected"));
    render(<ConnectionBanner />);
    expect(screen.queryByTestId("connection-banner")).toBeNull();
  });
});
