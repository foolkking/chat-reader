"use client";
import { useEffect, useMemo } from "react";
import Markdown from "react-markdown";
import { richMarkdownRemarkPlugins } from "../rich-markdown/rich-markdown-config";
import { verifyImportedTableTree } from "./delimited-table-import";

export function DelimitedImportProbe({ markdown, values, onResult }: {
  markdown: string; values: readonly (readonly string[])[];
  onResult: (markdown: string, valid: boolean) => void;
}) {
  const probe = useMemo(() => {
    let valid = false;
    return {
      plugin: () => (tree: Parameters<typeof verifyImportedTableTree>[0]) => {
        valid = verifyImportedTableTree(tree, values); tree.children = [];
      },
      result: () => valid,
    };
  }, [markdown, values]);
  useEffect(() => { onResult(markdown, probe.result()); }, [markdown, onResult, probe]);
  return <Markdown remarkPlugins={richMarkdownRemarkPlugins([probe.plugin])} skipHtml>{markdown}</Markdown>;
}
