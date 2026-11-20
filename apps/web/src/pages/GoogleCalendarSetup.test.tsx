import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../lib/api";
import { GoogleCalendarSetup } from "./GoogleCalendarSetup";

vi.mock("../state/auth", () => ({
  useAuth: () => ({ expire: vi.fn() }),
}));

afterEach(() => vi.restoreAllMocks());

it.each([
  ["https://accounts.google.com/o/oauth2/v2/auth?state=demo", true],
  ["https://accounts.google.com.example.test/o/oauth2/v2/auth", false],
])("checks the Google consent link before rendering it", async (url, allowed) => {
  vi.spyOn(api, "googleCalendarStatus").mockResolvedValue({ configured: true, sign_in_available: true });
  const start = vi.spyOn(api, "startGoogleCalendarSignIn").mockResolvedValue({ authorization_url: url });
  render(<GoogleCalendarSetup />);
  fireEvent.change(await screen.findByRole("textbox", { name: "Google account label" }), {
    target: { value: "Calendar account" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Add Google account" }));
  if (allowed) {
    const link = await screen.findByRole("link", { name: "Continue to Google" });
    expect(link).toHaveAttribute("href", url);
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  } else {
    expect(await screen.findByText("Could not start Google sign-in.")).toBeVisible();
    expect(screen.queryByRole("link", { name: "Continue to Google" })).not.toBeInTheDocument();
  }
  expect(start).toHaveBeenCalledWith("Calendar account");
});
