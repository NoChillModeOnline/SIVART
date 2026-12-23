# Spec: real DAG pipeline stages with a model per stage

## Problem
The desktop's Scanner, Planner, Worker and Auditor nodes were drawn from run status alone. No stage did
any work of its own, Planner always read "not reported", and no model could be chosen per stage.

## Behavior
- A model-backed summary (`project-status`, `status-note-drafter`) runs four stages in order:

| Stage | Does |
|---|---|
| Scanner | condenses the repository facts, which code collected, into notes |
| Planner | outlines the summary |
| Worker | writes the summary |
| Auditor | code rejects a summary naming a commit the facts do not contain; its model adds a review |

- Each stage records `status` events: `{"status": "stage", "stage", "state", "model"}`.
- Each stage may have its own model pick. Order: the stage's pick, then the run's model
  (app pick, `OLLAMA_MODEL`, fallbacks).
- Model text is untrusted data: no tools, stored as `model` commentary, capped per stage.

## Failures
- No model available (Ollama unreachable, or no configured model installed): all four stages are
  `not_run` and the summary comes from the template.
- Scanner, Planner or Worker fails: the stage is `failed`, the summary comes from the template,
  `degraded_reason` holds the provider's reason code.
- Empty summary: `empty_reply`. Unknown commit id: `audit_failed`. Both use the template.
- Only the review call fails: the checked summary is kept, `degraded_reason` is `review_unavailable`.

## Out of scope
`meeting-prep` (no model), the web app's display, and models other than the local ones already detected.
