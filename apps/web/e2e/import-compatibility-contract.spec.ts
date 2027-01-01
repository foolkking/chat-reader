import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

function source(path: string): string {
  return readFileSync(resolve(process.cwd(), path), "utf8");
}

test("JSON context recognizes single-role Markdown without accepting arbitrary Markdown", () => {
  const route = source("../api/app/api/routes/imports.py");
  const parser = source("../api/app/services/import_pipeline/exporter_markdown_parser.py");
  const streamParser = source("../api/app/services/import_pipeline/exporter_pair_stream.py");
  const canonical = source("../api/app/services/import_pipeline/canonical_draft.py");

  expect(route).toContain("def _preview_indexed_sources(files: list[UploadFile]");
  expect(route).toContain("markdown_path=markdown_docs[0].path, require_structure=True");
  expect(route).toContain("check_markdown_only(companion.path)");
  expect(parser).toContain("A single-role export requires the paired");
  expect(parser).toContain("expected = [message for message in expected_messages or [] if not message.is_empty]");
  expect(streamParser).toContain('recognized = roles == {"user", "assistant"}');
  expect(streamParser).toContain("if require_structure and not recognized and roles:");
  expect(streamParser).toContain("normalize_text(section.time) == normalize_text(message.time)");
  expect(canonical).toContain('PARSER_VERSION = "chat-reader-import-v6"');
  expect(canonical).toContain('MARKDOWN_PARSER_VERSION = "markdown-parser-v5"');
});

test("import preview exposes bounded alignment diagnostics and localizes structured errors", () => {
  const schema = source("../api/app/schemas/import_schema.py");
  const preview = source("features/import/import-preview-card.tsx");
  const api = source("lib/api-request.ts");

  expect(schema).toContain("class ImportAlignmentIssue");
  expect(schema).toContain("ignored_json_empty_count");
  expect(schema).toContain("ignored_markdown_empty_count");
  expect(preview).toContain('data-testid="import-empty-message-summary"');
  expect(preview).toContain('data-testid="import-alignment-issues"');
  expect(source("lib/api.ts")).toMatch(/import {[^}]*fetchJson[^}]*} from "\.\/api-request"/);
  expect(source("lib/api.ts")).toContain('fetchJson<ImportPreviewResponse>("/api/imports/preview"');
  expect(api).toContain("throw await getApiRequestError(response, path)");
  expect(api).toContain('typeof detail?.code === "string"');
  expect(api).toContain("localizedImportError(code)");
  expect(api).toContain("JSON 与 Markdown 存在多个同等可靠的配对结果");
});
