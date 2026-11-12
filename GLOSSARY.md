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
The classification of a tool or skill by the harm it could cause: read, internal write, or external effect.
_Avoid_: Permission level, severity

### Runs

**Run**:
One execution of a skill.
_Avoid_: Job, task

**Child run**:
A run started inline by a skill through the spawn mechanism, linked to its parent run. Depth is one.
_Avoid_: Sub-agent (in new text; ADR 0004 keeps its title)
