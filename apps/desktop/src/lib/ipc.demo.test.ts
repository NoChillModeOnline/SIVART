import { describe, expect, it } from "vitest";
import { demoIpc } from "./demo";
import { ipc } from "./ipc";

describe("ipc facade outside Tauri", () => {
  it("has the same keys as demoIpc and returns demo answers", async () => {
    expect("__TAURI_INTERNALS__" in window).toBe(false);
    expect(Object.keys(ipc).sort()).toEqual(Object.keys(demoIpc).sort());
    expect(await ipc.envStatus()).toEqual({
      found: false, has_token: false, path: null, api_base: "http://127.0.0.1:8000", api_source: "default",
    });
    expect(await ipc.apiRoots()).toEqual(["/workspace/demo"]);
    expect(await ipc.approvedRoots()).toEqual(["/workspace/demo"]);
    expect(await ipc.transcribeAudio(new Uint8Array(), "audio/webm")).toBe("demo transcript");
    expect((await ipc.runReport("r")).text).toContain("Demo report");
    expect((await ipc.readProjectContext("/p")).root).toBe("/p");
    expect((await ipc.spawnSubagent({} as never)).status).toBe("queued");
    await expect(ipc.speakText("hi")).rejects.toBe("voice_off");
    await expect(ipc.connect("t")).resolves.toBeUndefined();
  });
});
