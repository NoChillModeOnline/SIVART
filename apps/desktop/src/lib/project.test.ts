import { describe, expect, it } from "vitest";
import { displayPath } from "./project";

describe("displayPath", () => {
  it.each([
    ["\\\\?\\D:\\App Development\\SIVART", "D:\\App Development\\SIVART"],
    ["\\\\?\\UNC\\srv\\share\\repo", "\\\\srv\\share\\repo"],
    ["\\\\?\\unc\\srv\\share", "\\\\srv\\share"],
    ["D:\\work\\repo", "D:\\work\\repo"],
    ["F:/repo", "F:/repo"],
    ["/home/me/repo", "/home/me/repo"],
    ["\\\\srv\\share", "\\\\srv\\share"],
    ["", ""],
  ])("%s is shown as %s", (raw, shown) => {
    expect(displayPath(raw)).toBe(shown);
  });

  it("drops the verbatim prefix only at the start of the path", () => {
    expect(displayPath("D:\\a\\\\?\\b")).toBe("D:\\a\\\\?\\b");
  });
});
