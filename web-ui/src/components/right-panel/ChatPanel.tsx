"use client";

import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { AlertTriangle, ArrowUp, Check, Copy, Loader2, Sofa, Sparkles } from "lucide-react";
import { DEFAULT_SCENE_ID, getScene } from "@/lib/sceneCatalog";
import { usePlacementChat, type ChatMessage } from "@/store/placementChat";
import { useObjectStore } from "@/store/objects";
import { useViewerStore } from "@/store/viewer";
import { focusObject } from "@/lib/focusObject";

// lib/dialog.ts reads the messages; the Module C service finds the spots (MiniCPM5 + scan checks).

const SUGGESTIONS = ["有哪些家具？", "我想放衣櫃", "把狗放到床旁邊", "把鯊魚擺到床上"];

export default function ChatPanel() {
  const messages = usePlacementChat((s) => s.messages);
  const busy = usePlacementChat((s) => s.busy);
  const service = usePlacementChat((s) => s.service);
  const send = usePlacementChat((s) => s.send);
  const checkService = usePlacementChat((s) => s.checkService);
  const scene = getScene(useViewerStore((s) => s.sceneId));
  const [draft, setDraft] = useState("");
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    void checkService();
  }, [checkService]);

  useEffect(() => {
    // Scroll only the message list (scrollIntoView would also scroll the
    // overflow-hidden panel ancestors).
    const el = listRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages]);

  useEffect(() => {
    // On a phone a reply can arrive while the panel is closed, and the keyboard shrinks it.
    const el = listRef.current;
    if (!el) return;
    const observer = new ResizeObserver(() => {
      el.scrollTop = el.scrollHeight;
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const submit = (text: string) => {
    if (!text.trim() || busy) return;
    void send(text);
    setDraft("");
    if (inputRef.current) inputRef.current.style.height = "";
  };

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    submit(draft);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    // Enter sends; Shift+Enter is a newline. Ignore Enter while an IME
    // (e.g. Zhuyin / Pinyin) is composing, or confirming a candidate would send.
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit(draft);
    }
  };

  // Only worth a line when something is wrong.
  const status = !scene.placementRoom
    ? `AI placement works in ${getScene(DEFAULT_SCENE_ID).name}`
    : service === "offline"
      ? "Module C service offline"
      : null;

  return (
    <div className="flex h-full flex-col">
      <div ref={listRef} className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-4">
        {messages.map((m, i) =>
          m.role === "user" ? (
            <div key={m.id} className="flex justify-end">
              <p className="max-w-[85%] rounded-2xl rounded-br-sm bg-indigo-500 px-3 py-2 text-sm whitespace-pre-wrap text-white">
                {m.text}
              </p>
            </div>
          ) : (
            <AssistantMessage key={m.id} message={m} last={i === messages.length - 1} />
          ),
        )}
      </div>

      <div className="border-t border-zinc-800 px-3 pt-3 pb-2">
        <div className="mb-2 flex flex-wrap gap-1.5">
          {SUGGESTIONS.map((s) => (
            <button
              key={s}
              type="button"
              disabled={busy}
              onClick={() => submit(s)}
              className="rounded-full border border-zinc-800 px-2.5 py-1 text-xs text-zinc-400 transition-colors hover:border-zinc-600 hover:text-zinc-200 disabled:opacity-50"
            >
              {s}
            </button>
          ))}
        </div>
        <form
          onSubmit={onSubmit}
          className="rounded-xl border border-zinc-800 bg-zinc-900 focus-within:border-indigo-500"
        >
          <label htmlFor="chat-input" className="sr-only">
            Message
          </label>
          <textarea
            id="chat-input"
            ref={inputRef}
            rows={1}
            value={draft}
            onChange={(e) => {
              setDraft(e.target.value);
              // Auto-grow up to the max-height set below.
              e.target.style.height = "auto";
              e.target.style.height = `${e.target.scrollHeight}px`;
            }}
            onKeyDown={onKeyDown}
            placeholder="例如：我想放衣櫃"
            className="block max-h-36 w-full resize-none bg-transparent px-3 pt-2.5 text-sm text-zinc-100 placeholder:text-zinc-500 focus:outline-none"
          />
          <div className="flex items-center justify-end px-2 pb-2">
            <button
              type="submit"
              disabled={!draft.trim() || busy}
              title="Send"
              className="flex size-7 items-center justify-center rounded-full bg-indigo-500 text-white transition-colors hover:bg-indigo-400 disabled:bg-zinc-800 disabled:text-zinc-600"
            >
              {busy ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <ArrowUp className="size-4" aria-hidden />}
              <span className="sr-only">Send</span>
            </button>
          </div>
        </form>
        {status && (
          <p className="mt-1.5 truncate text-center text-[11px] text-amber-400/80" title={status}>
            {status}
          </p>
        )}
      </div>
    </div>
  );
}

function AssistantMessage({ message: m, last }: { message: ChatMessage; last: boolean }) {
  const send = usePlacementChat((s) => s.send);
  const select = useObjectStore((s) => s.select);
  const objects = useObjectStore((s) => s.objects);
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(m.text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    } catch {
      // clipboard unavailable
    }
  };

  return (
    <div className="flex gap-2.5">
      <span
        className={`mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-full ${
          m.status === "error" ? "bg-amber-500/15 text-amber-400" : "bg-indigo-500/15 text-indigo-400"
        }`}
      >
        {m.status === "pending" ? (
          <Loader2 className="size-3.5 animate-spin" aria-hidden />
        ) : m.status === "error" ? (
          <AlertTriangle className="size-3.5" aria-hidden />
        ) : (
          <Sparkles className="size-3.5" aria-hidden />
        )}
      </span>
      <div className="min-w-0 flex-1 space-y-2">
        <p className="text-sm leading-relaxed whitespace-pre-wrap text-zinc-200">{m.text}</p>
        {m.placed?.map((p) => {
          const exists = objects.some((o) => o.id === p.objectId);
          return (
            <button
              key={p.objectId}
              type="button"
              disabled={!exists}
              onClick={() => {
                select(p.objectId);
                focusObject(p.objectId);
              }}
              title={exists ? "Show in scene" : "Removed from the scene"}
              className="flex w-full items-center gap-2 rounded-lg border border-zinc-800 bg-zinc-900 p-2.5 text-left transition-colors enabled:hover:border-zinc-700 disabled:opacity-50"
            >
              <Sofa className="size-4 shrink-0 text-indigo-400" aria-hidden />
              <span className="min-w-0">
                <span className="block text-sm font-medium text-zinc-100">{p.name}</span>
                <span className="block truncate font-mono text-[11px] text-zinc-500">{p.detail}</span>
              </span>
            </button>
          );
        })}
        {last && m.status !== "pending" && !!m.choices?.length && (
          <div className="flex flex-wrap gap-2">
            {m.choices.map((c) => (
              <button
                key={c.label}
                type="button"
                onClick={() => void send(c)}
                className="rounded-lg border border-indigo-500/50 bg-indigo-500/10 px-3 py-1.5 text-sm text-indigo-200 transition-colors hover:bg-indigo-500/25 mobile:py-2.5"
              >
                {c.label}
              </button>
            ))}
          </div>
        )}
        {m.status !== "pending" && (
          <div className="flex gap-1 text-zinc-600">
            <button
              type="button"
              title="Copy"
              onClick={copy}
              className="rounded p-1 transition-colors hover:bg-zinc-800 hover:text-zinc-300"
            >
              {copied ? <Check className="size-3.5" aria-hidden /> : <Copy className="size-3.5" aria-hidden />}
              <span className="sr-only">Copy</span>
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
