import { loader } from "@monaco-editor/react";
import * as monaco from "monaco-editor/editor/editor.api";
import EditorWorker from "monaco-editor/editor/editor.worker?worker";

// Bundle Monaco locally: the default loader pulls from a CDN, which the app's CSP forbids and
// which would fail offline. Only the base editor worker is needed (plain text diffs).
self.MonacoEnvironment = { getWorker: () => new EditorWorker() };
loader.config({ monaco });
