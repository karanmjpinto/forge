import { describe, expect, it } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { DiffViewer } from "../diff-viewer";

const SAMPLE_DIFF = `diff --git a/src/app.ts b/src/app.ts
index 1234567..abcdefg 100644
--- a/src/app.ts
+++ b/src/app.ts
@@ -10,5 +10,8 @@
 function hello() {
-  console.log("old");
+  console.log("new");
+  return true;
 }
+
+export { hello };
`;

describe("DiffViewer", () => {
  it("renders nothing for empty diff", () => {
    render(<DiffViewer diff="" />);
    expect(screen.getByText(/No diff produced/i)).toBeInTheDocument();
  });

  it("renders raw content for non-unified diff", () => {
    render(<DiffViewer diff="just some text" />);
    expect(screen.getByText("just some text")).toBeInTheDocument();
  });

  it("renders file header with path", () => {
    render(<DiffViewer diff={SAMPLE_DIFF} />);
    expect(screen.getByText("src/app.ts")).toBeInTheDocument();
  });

  it("shows addition and removal counts", () => {
    render(<DiffViewer diff={SAMPLE_DIFF} />);
    // 4 additions: console.log("new"), return true, empty line, export { hello }
    // 1 removal: console.log("old")
    expect(screen.getByText("+4")).toBeInTheDocument();
    expect(screen.getByText("-1")).toBeInTheDocument();
  });

  it("renders added lines with + sign", () => {
    render(<DiffViewer diff={SAMPLE_DIFF} />);
    expect(screen.getByText('console.log("new");')).toBeInTheDocument();
    expect(screen.getByText("return true;")).toBeInTheDocument();
    expect(screen.getByText("export { hello };")).toBeInTheDocument();
  });

  it("renders removed lines", () => {
    render(<DiffViewer diff={SAMPLE_DIFF} />);
    expect(screen.getByText('console.log("old");')).toBeInTheDocument();
  });

  it("renders context lines", () => {
    render(<DiffViewer diff={SAMPLE_DIFF} />);
    expect(screen.getByText("function hello() {")).toBeInTheDocument();
  });

  it("collapses and expands file on click", () => {
    render(<DiffViewer diff={SAMPLE_DIFF} />);
    const buttons = screen.getAllByRole("button");
    // The file header button is the first (and only) one
    const fileButton = buttons[0];
    // Initially expanded
    expect(screen.getByText('console.log("new");')).toBeInTheDocument();
    // Collapse
    fireEvent.click(fileButton);
    expect(screen.queryByText('console.log("new");')).not.toBeInTheDocument();
    // Expand again
    fireEvent.click(fileButton);
    expect(screen.getByText('console.log("new");')).toBeInTheDocument();
  });
});
