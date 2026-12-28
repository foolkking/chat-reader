"use client";

import { useParams, useRouter } from "next/navigation";
import { type Ref, useEffect, useRef, useState } from "react";
import { getConversation, getConversationMessages } from "../../../../lib/api";
import type { ConversationDetail, MessageListItem } from "../../../../lib/types";
import { usePreferences } from "../../../../components/preferences-provider";
import { MessageItem } from "../../../../features/conversations/message-item";
import { loadPrintMessages, PrintSnapshotChanged, type PrintRange } from "./print-messages";

// Keep small drafts one click away. Ask before rendering a very large DOM.
const AUTO_PREPARE_MESSAGES = 2_000;
type Selection = PrintRange & { revision: number };

export default function ConversationPrintPage() {
  const params = useParams<{ conversationId: string }>();
  const id = params?.conversationId ?? "";
  return <PrintDraft key={id} conversationId={id} />;
}

function PrintDraft({ conversationId }: { conversationId: string }) {
  const router = useRouter();
  const { resolvedLocale } = usePreferences();
  const zh = resolvedLocale === "zh-CN";
  const [conversation, setConversation] = useState<ConversationDetail | null>(null);
  const [messages, setMessages] = useState<MessageListItem[]>([]);
  const [range, setRange] = useState<Selection | null>(null);
  const [loaded, setLoaded] = useState(0);
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<"loading" | "choose" | "ready" | "error" | "changed">("loading");
  const action = useRef<HTMLButtonElement>(null);
  const request = useRef<AbortController | null>(null);
  const restoreFocus = useRef(false);

  useEffect(() => {
    if (restoreFocus.current && state !== "loading") {
      action.current?.focus();
      restoreFocus.current = false;
    }
  }, [state]);

  useEffect(() => {
    const controller = new AbortController();
    request.current = controller;
    const { signal } = controller;
    void (async () => {
      try {
        if (!conversationId) throw new Error();
        const detail = await getConversation(conversationId, signal);
        if (signal.aborted) return;
        if (detail.id !== conversationId) throw new PrintSnapshotChanged();
        setConversation(detail);
        if (range && (range.last > detail.message_count || range.revision !== detail.offline_revision)) {
          throw new PrintSnapshotChanged();
        }
        if (!detail.message_count || (!range && detail.message_count > AUTO_PREPARE_MESSAGES)) {
          setState("choose");
          return;
        }
        const rows = await loadPrintMessages(detail, range ?? { first: 1, last: detail.message_count }, signal,
          (offset, limit, signal) => getConversationMessages(conversationId, { includeBlocks: true, limit, offset, signal }),
          signal => getConversation(conversationId, signal), setLoaded);
        if (signal.aborted) return;
        setMessages(rows);
        setState("ready");
      } catch (error) {
        if (!signal.aborted) setState(error instanceof PrintSnapshotChanged ? "changed" : "error");
      }
    })();
    return () => controller.abort();
  }, [attempt, conversationId, range]);

  function choose() {
    request.current?.abort();
    restoreFocus.current = true;
    setMessages([]);
    setState("choose");
  }

  function prepare(next: Selection | null) {
    restoreFocus.current = true;
    setMessages([]);
    setLoaded(0);
    setState("loading");
    setRange(next);
    setAttempt(n => n + 1);
  }

  const title = conversation?.display_title || conversation?.title || "";
  const total = conversation?.message_count ?? 0;
  const selected = range ? range.last - range.first + 1 : total;
  const partial = state === "ready" && range && messages.length !== total;
  return (
    <main className="print-reading-draft mx-auto max-w-5xl bg-page px-4 py-6 text-primary sm:px-8">
      <header className="print-reading-draft-toolbar mb-6 flex flex-wrap items-start justify-between gap-3 border-b border-ui pb-4">
        <div className="min-w-0 flex-1 basis-64">
          <p className="text-xs text-secondary">{zh ? "对话打印稿" : "Conversation print view"}</p>
          <h1 className="mt-1 break-words text-2xl font-semibold">{title}</h1>
          {conversation && <p className="mt-1 text-sm tabular-nums text-secondary">
            {partial && range
              ? zh ? `第 ${range.first}–${range.last} 条，共 ${total} 条消息` : `Messages ${range.first}–${range.last} of ${total}`
              : zh ? `共 ${total} 条消息` : `${total} messages`}
          </p>}
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" className="btn-secondary min-h-11 px-4" onClick={() => router.push(`/conversations/${conversationId}`)}>{zh ? "返回阅读" : "Back to reader"}</button>
          {state === "ready" && <>
            {total > 1 && <button type="button" className="btn-secondary min-h-11 px-4" onClick={choose}>{zh ? "更改范围" : "Change range"}</button>}
            <button ref={action} type="button" className="btn-primary min-h-11 px-4" onClick={() => window.print()}>{zh ? "打印" : "Print"}</button>
          </>}
        </div>
      </header>
      {state === "loading" && <div className="flex flex-wrap items-center gap-3">
        <p role="status" className="text-sm tabular-nums text-secondary">
          {zh ? "正在准备打印稿…" : "Preparing print view…"} {selected > 0 && `${loaded} / ${selected}`}
        </p>
        {total > 0 && <button type="button" className="btn-secondary min-h-11 px-4" onClick={choose}>{zh ? "取消" : "Cancel"}</button>}
      </div>}
      {state === "choose" && conversation && (total === 0
        ? <p role="status">{zh ? "暂无可打印的消息。" : "No messages to print."}</p>
        : <PrintSelection key={conversation.offline_revision} detail={conversation} range={range} prepare={prepare} zh={zh} action={action} />)}
      {(state === "error" || state === "changed") && <div className="flex flex-wrap items-center gap-3">
        <p role="alert" className="text-sm text-[var(--danger)]">{state === "changed"
          ? zh ? "消息有变化或未读全，请重新载入后确认范围。" : "Messages changed or were incomplete. Reload to confirm the range."
          : zh ? "打印稿未准备好，请检查连接后重试。" : "Could not prepare the print view. Check your connection and retry."}</p>
        <button ref={action} type="button" className="btn-secondary min-h-11 px-4" onClick={() => prepare(state === "changed" ? null : range)}>
          {state === "changed" ? zh ? "重新载入" : "Reload" : zh ? "重试" : "Retry"}
        </button>
      </div>}
      <section aria-label={zh ? "对话正文" : "Conversation body"} className="space-y-5">
        {messages.map((message) => (
          <MessageItem
            key={message.id}
            message={message}
            readOnly
            scrollRootMode="window"
            conversationTitle={title}
            attachmentAccess={{ kind: "owner" }}
          />
        ))}
      </section>
    </main>
  );
}

function PrintSelection({ detail, range, prepare, zh, action }: {
  detail: ConversationDetail;
  range: Selection | null;
  prepare: (selection: Selection) => void;
  zh: boolean;
  action: Ref<HTMLButtonElement>;
}) {
  const total = detail.message_count;
  const [start, setStart] = useState(String(range?.first ?? 1));
  const [end, setEnd] = useState(String(range?.last ?? total));
  const first = Number(start), last = Number(end);
  const all = first === 1 && last === total;
  return (
    <form className="flex flex-wrap items-end gap-3 text-sm" onSubmit={event => {
      event.preventDefault();
      prepare({ first, last, revision: detail.offline_revision });
    }}>
      <label className="grid gap-1 text-secondary">
        {zh ? "起始消息" : "First message"}
        <input required type="number" min={1} max={total} value={start} onChange={event => setStart(event.target.value)}
          className="min-h-11 w-28 rounded-md border border-ui bg-surface px-3 tabular-nums text-primary" />
      </label>
      <label className="grid gap-1 text-secondary">
        {zh ? "结束消息" : "Last message"}
        <input required type="number" min={first || 1} max={total} value={end} onChange={event => setEnd(event.target.value)}
          className="min-h-11 w-28 rounded-md border border-ui bg-surface px-3 tabular-nums text-primary" />
      </label>
      <button ref={action} type="submit" className="btn-primary min-h-11 px-4">
        {all ? zh ? "准备全文" : "Prepare full draft" : zh ? "预览所选范围" : "Preview range"}
      </button>
      {!all && <button type="button" className="btn-secondary min-h-11 px-4" onClick={() => {
        setStart("1");
        setEnd(String(total));
      }}>{zh ? "选取全部" : "Select all"}</button>}
    </form>
  );
}
