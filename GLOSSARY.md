# SIVART

An approval-gated personal AI chief of staff: models propose, deterministic code decides, and only the owner can approve effects.

## Language

### Proposing and authorizing

**Proposal**:
What a model returns: either a tool call or a reason for declining. Untrusted until validated.
_Avoid_: Action, suggestion

**Tool call**:
A single requested invocation of a tool, with its arguments. Untrusted until validated and passed through the gate.
_Avoid_: Action, request, command

**Authorized action**:
A tool call that the action gate has cleared to run, either by policy or by owner approval. Only the gate produces one, and only the executor accepts one.
_Avoid_: Action, approved call

**Approval request**:
The pending record the owner decides on when policy requires approval for a tool call. The owner's decision to allow it is the **approval**.
_Avoid_: Request (alone), ticket

**Proposer**:
The model-backed component that turns request text into a proposal. It never executes anything.
_Avoid_: Planner, agent

### People

**Owner**:
The single human who may approve effects and use the owner API.
_Avoid_: Admin, user, approver

**Requester**:
Whoever submits a tool call: the owner, or a system component such as the proposer or the Discord bot.
_Avoid_: Caller, client

### Capabilities

**Tool**:
A single capability invoked as one tool call. Always passes through the action gate.
_Avoid_: Function, plugin

**Skill**:
A registered, multi-step capability that executes as a run. It reaches the action gate only for writes.
_Avoid_: Agent, workflow

**Risk tier**:
The classification of a tool or skill by the harm it could cause: read (local only), external read (a read from a
provider, allowed only for tools on an explicit list), internal write, or external effect.
_Avoid_: Permission level, severity

**Calendar sync**:
One run of the `calendar.fetch_month` tool for one connection and month: it reads the connection's enabled calendars from the provider
for the window from 7 days back to 30 days ahead (UTC midnight to UTC midnight) and stores them locally. It ends
`ok`, `rate_limited`, `expired`, `consent_required` or `error` (each recorded in `calendar_syncs`), or
**inconclusive** when the sync could not be read back or recorded, so nobody knows how it ended. An event is hidden
only after a fully successful fetch shows it gone.
_Avoid_: Refresh, import

**Demo account**:
A calendar account that uses the fake provider and sample events, created only when `DEMO_CALENDAR_ENABLED` is on.
It is flagged `demo` everywhere (decided by the provider, never the label) so it can never be mistaken for real
data.
_Avoid_: Test account, sandbox

**Removed account**:
An account the owner removed. Nothing is deleted: it is marked disconnected, its events are hidden, and for an
Outlook account its sign-in tokens are forgotten first. Signing in again with the same Microsoft account brings it back.
_Avoid_: Deleted account

**Callback listener**:
The small server on `127.0.0.1` (port 8765 by default) that Microsoft sends the browser back to at the end of an
Outlook sign-in. It serves one page, answers two fixed strings and reflects nothing; it is separate from the owner API,
which has no public route for it.
_Avoid_: Callback route, redirect endpoint

**Sign-in attempt**:
One time the owner started adding an Outlook account, and how it ended (`pending`, `connected`, `consent_required`,
`abandoned` or `failed`). It exists because a tenant that blocks consent at the first sign-in leaves no account to
carry a status. A short in-memory history; no tokens, codes or Microsoft text.
_Avoid_: Login, session

### Runs

**Model provider**:
The local-only model interface a run uses for commentary. Distinct from the proposer.
_Avoid_: Backend, LLM

**Approved roots**:
The directories a skill may read; nothing outside them is readable.
_Avoid_: Allowed paths, repo roots

**Run**:
One execution of a skill.
_Avoid_: Job, task

**Child run**:
A run started inline by a skill through the spawn mechanism, linked to its parent run. Depth is one.
_Avoid_: Sub-agent (in new text; ADR 0004 keeps its title)

**Proposal**:
A tool call a run parked for the owner through the proposal sink. It runs only after the owner approves it and
then executes the approval request that approving creates.
_Avoid_: Pending action, draft action
