// monaco-editor's exports map exposes `./*` -> esm/vs/*.js without types. The slim editor API
// (no bundled languages or language workers) has the same shape as the package root.
declare module "monaco-editor/editor/editor.api" {
  export * from "monaco-editor";
}
