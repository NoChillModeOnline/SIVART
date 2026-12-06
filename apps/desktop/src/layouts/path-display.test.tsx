import { render, screen, within } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { ProjectSetup } from "../components/left/ProjectSetup";
import { useAgentStore } from "../store/useAgentStore";
import { useProjectStore } from "../store/useProjectStore";
import { TopBar } from "./TopBar";

// Windows canonicalizes folders to `\\?\D:\x`. People read the plain path; the app still sends the original.
const VERBATIM = "\\\\?\\D:\\work\\repo";
const PLAIN = "D:\\work\\repo";

beforeAll(() => {
  class RO {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  vi.stubGlobal("ResizeObserver", RO);
  window.matchMedia ??= ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as never;
});

beforeEach(() => {
  useAgentStore.setState(useAgentStore.getInitialState(), true);
  useProjectStore.setState(useProjectStore.getInitialState(), true);
});

describe("project path display", () => {
  it("the top bar shows the plain path and keeps the original in the store", () => {
    useAgentStore.setState({ projectPath: VERBATIM });
    render(<TopBar />);
    const shown = screen.getByTestId("project-path");
    expect(shown).toHaveTextContent(PLAIN);
    expect(shown.textContent).not.toContain("?");
    expect(shown).toHaveAttribute("title", PLAIN);
    expect(useAgentStore.getState().projectPath).toBe(VERBATIM);
  });

  it("the top bar still says when there is no project", () => {
    render(<TopBar />);
    expect(screen.getByTestId("project-path")).toHaveTextContent(/No project/);
  });

  it("the folder list shows plain paths but selects by the original value", () => {
    useProjectStore.setState({ desktopRoots: [VERBATIM] });
    useAgentStore.setState({ projectPath: VERBATIM });
    render(<ProjectSetup />);
    const select = screen.getByLabelText("Project folder");
    const option = within(select).getByRole("option", { name: PLAIN }) as HTMLOptionElement;
    expect(option.value).toBe(VERBATIM);
    expect(select).toHaveValue(VERBATIM);
  });

  it("a folder that is not in the list is also shown plain", () => {
    useProjectStore.setState({ desktopRoots: ["D:\\other"] });
    useAgentStore.setState({ projectPath: VERBATIM });
    render(<ProjectSetup />);
    expect(within(screen.getByLabelText("Project folder")).getByRole("option", { name: PLAIN })).toBeInTheDocument();
  });
});
