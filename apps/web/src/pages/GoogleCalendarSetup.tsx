import { useState } from "react";
import { Button } from "../components/ui/button";
import { Card, CardTitle, Notice } from "../components/ui/card";
import { api } from "../lib/api";
import { usePoll } from "../lib/usePoll";

export function GoogleCalendarSetup() {
  const status = usePoll(api.googleCalendarStatus, 15_000);
  const [label, setLabel] = useState("");
  const [link, setLink] = useState("");
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);

  async function start() {
    setPending(true);
    setFailed(false);
    setLink("");
    try {
      const { authorization_url } = await api.startGoogleCalendarSignIn(label.trim());
      const url = new URL(authorization_url);
      if (url.origin !== "https://accounts.google.com" || url.username || url.password ||
          url.pathname !== "/o/oauth2/v2/auth") throw new Error("invalid sign-in link");
      setLink(url.href);
    } catch {
      setFailed(true);
    } finally {
      setPending(false);
    }
  }

  return (
    <Card aria-label="Google Calendar setup">
      <CardTitle>Google Calendar</CardTitle>
      {!status.data?.configured ? (
        <p className="text-muted">Configure a Google Calendar OAuth client to add accounts.</p>
      ) : !status.data.sign_in_available ? (
        <Notice tone="warn">Google sign-in is unavailable. Check the callback and encrypted token storage.</Notice>
      ) : (
        <form className="space-y-2" onSubmit={(event) => { event.preventDefault(); void start(); }}>
          <label className="block">
            Google account label{" "}
            <input className="rounded border bg-bg p-1" value={label} maxLength={100}
              onChange={(event) => setLabel(event.target.value)} required />
          </label>
          <Button type="submit" disabled={pending || !label.trim()}>Add Google account</Button>
          {link && <p><a className="underline" href={link} target="_blank" rel="noopener noreferrer">Continue to Google</a> on the PC running SIVART.</p>}
          {failed && <Notice tone="bad">Could not start Google sign-in.</Notice>}
        </form>
      )}
    </Card>
  );
}
