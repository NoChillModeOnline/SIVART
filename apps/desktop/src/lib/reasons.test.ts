import { describe, expect, it } from "vitest";
import { reasonText } from "./reasons";

// Every reason code a run can fail with (packages/runs/service.py `_reason_for`, the collector, and
// the run service's own codes). The web app explains each; the desktop must not show a bare code.
const RUN_FAILURE_CODES = [
  "path_denied", "not_a_git_repo", "git_unavailable", "git_timeout", "unsafe_repo_config",
  "gitdir_outside_roots", "invalid_input", "spawn_denied", "child_failed", "timeout",
  "internal_error", "manifest_changed", "worker_restarted",
];

describe("reasonText", () => {
  it.each(RUN_FAILURE_CODES)("explains the run failure %s", (code) => {
    expect(reasonText(code)).not.toBe(code);
  });

  it("falls back to the code itself for one it does not know", () => {
    expect(reasonText("brand_new_code")).toBe("brand_new_code");
  });
});
