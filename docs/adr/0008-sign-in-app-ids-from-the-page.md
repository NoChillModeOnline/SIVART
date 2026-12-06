# ADR 0008: Sign-in app ids entered in Integrations

- Status: accepted (2026-12-06)
- Extends: [ADR 0007](0007-unified-calendar-by-month.md). Its read-only rule, `UntrustedText`, loopback
  sign-in and token-handling decisions still stand.

## Context

Outlook and Google calendars need SIVART registered with each provider: an Entra application id, and
a Google Desktop OAuth client id and secret. Until now the owner copied those into `.env` and
restarted the API, which was the most tedious step of connecting a calendar. The owner asked to
enter them in Integrations instead. Registering the app at the provider cannot be removed or
scripted for Google; only the copying, the file edit and the restart can.

## Decision

1. **Where the values go.** `PUT /calendar/providers/{provider}/credentials` takes the Entra id (a
   GUID), or the Google client id (`...apps.googleusercontent.com`) and secret, and keeps them in
   `calendar-clients.tokens`: the same encrypted per-user store as the calendar tokens
   (`msal-extensions`: DPAPI, Keychain or libsecret), outside the repo and every approved root.
   Where the platform has none they stay in memory, so a restart means entering them again. There
   is no plaintext fallback. Each value is checked before it is kept and checked again when read.
2. **`.env` wins.** A provider configured in `.env` is never changed from the page (409
   `configured_in_env`); saved ids are used only when `.env` has none.
3. **No restart.** Saving builds the provider and starts its loopback callback listener at once.
   `DELETE` stops the listener and forgets the ids. Replacing saved ids means removing them first
   (409 `already_configured`), and removal is refused while an account uses them (409
   `accounts_connected`), because that account's tokens could then not be revoked.
4. **Secrets never leave.** The route reads the body by hand: FastAPI's own 422 would echo the
   submitted value. Every failure is a fixed code (`invalid_credentials`, ...). No response, log
   line or audit row carries a value; the provider view says only where the ids come from
   (`env` or `saved`) and how they are kept. A secret is a `SecretStr` from acceptance onward.
5. **Same guard as every owner route.** The routes use `access.guard(Budget.RUN)` and are in the
   route sweep.
6. **Setup addresses are text.** The setup guide names Microsoft's and Google's consoles as
   addresses to copy, with a Copy button. They are constants in `apps/web/src/lib/integrations.ts`,
   never taken from the API, and are never rendered as links or opened by the app, so "the GUI opens
   only Microsoft's and Google's own sign-in hosts" is unchanged. A test asserts the page has no
   link to any outside address.
7. **Tests never touch the owner's store.** The throwaway e2e stack sets its own token folder and
   callback port.

## Consequences

- Saving a credential is a local configuration change, not an external side effect, so it does not
  pass through `ActionGate`.
- The Google client secret is not confidential for a Desktop client, but it is still treated as a
  secret here.
- An app registered for one tenant needs its Directory (tenant) id: the Outlook form takes it as an
  optional second value, checked (a GUID or `common`/`organizations`/`consumers`, never a free
  address), kept beside the app id and read back through the same check. It only picks the one path
  segment of `https://login.microsoftonline.com/`; `OUTLOOK_AUTHORITY` in `.env` still wins when it
  is not the default.
- Anything that can reach the owner API with the owner's token can replace unconfigured ids and so
  point sign-in at an app it controls. It could already do that by connecting any account; the
  sign-in still happens on Microsoft's or Google's own page, and tokens come back only to
  `127.0.0.1`.
