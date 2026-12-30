import { AlertTriangle, Check, CheckCircle2, ChevronLeft, Copy, Info, LoaderCircle, X } from "lucide-react";
import { createContext, type ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { Link, useBlocker, useNavigate } from "react-router";
import { type Done, post, Refusal } from "./api";
import { day, moment, readable, rupees } from "./format";
import type { Event, Me } from "./types";

export const MeContext = createContext<{ me: Me; refresh: (goTo?: string) => Promise<void> }>(null!);
export const useMe = () => useContext(MeContext).me;
export const useToday = () => useMe().user?.today ?? "";

// --- short notices at the bottom of the screen ---

type Note = { id: number; text: string; bad?: boolean; undo?: () => void };
const NoteContext = createContext<(text: string, more?: { bad?: boolean; undo?: () => void }) => void>(() => {});
export const useNotice = () => useContext(NoteContext);

export function Notices({ children }: { children: ReactNode }) {
  const [notes, setNotes] = useState<Note[]>([]);
  const last = useRef(0);
  const close = (id: number) => setNotes((all) => all.filter((n) => n.id !== id));
  const add = useCallback((text: string, more = {}) => {
    const id = ++last.current;
    setNotes([{ id, text, ...more }]); // one at a time, so they never pile up over the page
    setTimeout(() => close(id), 6000);
  }, []);
  return (
    <NoteContext value={add}>
      {children}
      <div role="status" aria-live="polite" className="pointer-events-none fixed inset-x-4 bottom-20 z-30 flex flex-col items-center gap-2 md:bottom-6">
        {notes.map((n) => (
          <div key={n.id} className={`pointer-events-auto flex max-w-lg items-center gap-3 rounded-xl px-4 py-3 text-white shadow-lg ${n.bad ? "bg-bad" : "bg-ink"}`}>
            <span>{n.text}</span>
            {n.undo && <button className="font-semibold underline" onClick={() => { n.undo!(); close(n.id); }}>Undo</button>}
            <button aria-label="Close" className="-mr-1 p-1" onClick={() => close(n.id)}><X size={18} /></button>
          </div>
        ))}
      </div>
    </NoteContext>
  );
}

// --- doing something ---

/** Run one change at a time, and keep the refusal so the screen can show it next to the button. */
export function useAction() {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const running = useRef(false);
  const run = useCallback(async <T,>(name: string, action: () => Promise<T>): Promise<T | undefined> => {
    if (running.current) return;
    running.current = true;
    setBusy(name);
    setError("");
    try {
      return await action();
    } catch (e) {
      if (!(e instanceof Refusal)) throw e;
      if (e.status !== 401) setError(e.message);
    } finally {
      running.current = false;
      setBusy("");
    }
  }, []);
  return { busy, error, setError, run };
}

/** Post, say what happened, then go where the backend says. */
export function useGo() {
  const navigate = useNavigate();
  const notice = useNotice();
  return useCallback(async (path: string, data?: Parameters<typeof post>[1]) => {
    const done = await post<Done>(path, data);
    if (done.notice) notice(done.notice);
    navigate(done.go + (done.payout !== undefined ? `?payout=${encodeURIComponent(done.payout)}` : ""), { flushSync: true });
  }, [navigate, notice]);
}

export function Button({ busy, children, className = "", ...rest }: { busy?: boolean } & React.ComponentProps<"button">) {
  return (
    <button type="button" className={`btn ${className}`} disabled={busy} {...rest}>
      {busy && <LoaderCircle size={18} className="animate-spin" aria-hidden />}
      {children}
    </button>
  );
}

export function CopyButton({ text, className = "" }: { text: string; className?: string }) {
  const [copied, setCopied] = useState(false);
  const notice = useNotice();
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2500);
    } catch {
      notice("Your browser did not allow copying. Select the text and copy it yourself.", { bad: true });
    }
  }
  return <Button className={className} onClick={copy}>{copied ? <Check size={18} /> : <Copy size={18} />}{copied ? "Copied" : "Copy message"}</Button>;
}

/** Ask before throwing away typed text. */
export function useUnsaved(changed: boolean) {
  const blocker = useBlocker(changed);
  useEffect(() => {
    if (blocker.state !== "blocked") return;
    if (window.confirm("You have changes that are not saved. Leave without saving them?")) blocker.proceed();
    else blocker.reset();
  }, [blocker]);
  useEffect(() => {
    if (!changed) return;
    const stop = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", stop);
    return () => window.removeEventListener("beforeunload", stop);
  }, [changed]);
}

// --- showing things ---

export function Page({ title, back, children, intro }: { title: string; intro?: ReactNode; back?: { to: string; label: string }; children?: ReactNode }) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    document.title = `${title} | Payout checker`;
    heading.current?.focus({ preventScroll: true }); // so screen readers announce the new screen
  }, [title]);
  return (
    <>
      {back && <Link to={back.to} className="mb-3 inline-flex min-h-8 items-center gap-1 font-medium text-brand hover:underline"><ChevronLeft size={18} />{back.label}</Link>}
      <h1 ref={heading} tabIndex={-1} className="outline-none">{title}</h1>
      {intro && <p className="mt-2 max-w-2xl text-soft">{intro}</p>}
      <div className="mt-6 space-y-6">{children}</div>
    </>
  );
}

export function Loading() {
  return <div role="status" className="flex items-center gap-3 py-16 text-soft"><LoaderCircle className="animate-spin" aria-hidden />Loading…</div>;
}

export function Problem({ error, reload }: { error: Refusal; reload?: () => void }) {
  return (
    <Page title={error.status === 404 ? "Nothing here" : "Something went wrong"} intro={error.message}>
      <div className="flex gap-3">{reload && error.status !== 404 && <Button onClick={reload}>Try again</Button>}<Link to="/" className="btn btn-plain">Go to the overview</Link></div>
    </Page>
  );
}

export function Box({ kind = "info", children }: { kind?: "info" | "warn" | "bad" | "good"; children: ReactNode }) {
  const [style, Icon] = {
    info: ["border-line bg-white", Info], warn: ["border-warn/30 bg-warn-bg text-warn", AlertTriangle],
    bad: ["border-bad/30 bg-bad-bg text-bad", AlertTriangle], good: ["border-brand/30 bg-mint text-brand-dark", CheckCircle2],
  }[kind] as [string, typeof Info];
  return (
    <div role={kind === "bad" ? "alert" : undefined} className={`flex gap-3 rounded-xl border px-4 py-3 ${style}`}>
      <Icon size={20} className="mt-0.5 shrink-0" aria-hidden /><div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}

export const Money = ({ of, className = "" }: { of: string; className?: string }) => <span className={`money ${className}`}>{rupees(of)}</span>;

export function Tag({ kind = "plain", children }: { kind?: "plain" | "warn" | "bad" | "good"; children: ReactNode }) {
  const style = { plain: "bg-page text-soft", warn: "bg-warn-bg text-warn", bad: "bg-bad-bg text-bad", good: "bg-mint text-brand-dark" }[kind];
  return <span className={`inline-flex items-center rounded-lg px-2 py-0.5 text-sm font-medium ${style}`}>{children}</span>;
}

/** Days are compared as text, which works because they are written year first. */
export function Due({ on, label = "Deadline" }: { on: string | null; label?: string }) {
  const today = useToday();
  if (!on) return null;
  const left = Math.round((Date.parse(on) - Date.parse(today)) / 86_400_000);
  if (left < 0) return <Tag kind="bad">{label} passed on {day(on)}</Tag>;
  return <Tag kind={left <= 7 ? "warn" : "plain"}>{label} {day(on)}{left === 0 ? ", today" : left <= 7 ? `, ${left} day${left === 1 ? "" : "s"} left` : ""}</Tag>;
}

export function History({ events }: { events: Event[] }) {
  if (!events.length) return null;
  return (
    <details className="card">
      <summary className="cursor-pointer font-semibold">History ({events.length})</summary>
      <ul className="mt-4 space-y-3">{events.map((h, i) => <li key={i}>{readable(h.action)}<span className="hint">{h.email}, {moment(h.at)}</span></li>)}</ul>
    </details>
  );
}

export function Confirm({ title, children, yes, busy, onYes, onNo }: { title: string; children: ReactNode; yes: string; busy: boolean; onYes: () => void; onNo: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => dialog.current?.showModal(), []);
  return (
    <dialog ref={dialog} onClose={onNo} aria-labelledby="confirm-title" className="m-auto w-[calc(100%-2rem)] max-w-md rounded-2xl p-6 text-ink backdrop:bg-ink/50">
      <h2 id="confirm-title">{title}</h2>
      <div className="mt-2 text-soft">{children}</div>
      <div className="mt-6 flex flex-wrap justify-end gap-3">
        <Button className="btn-plain" onClick={() => dialog.current?.close()}>Cancel</Button>
        <Button className="border-bad bg-bad hover:bg-bad" busy={busy} onClick={onYes}>{yes}</Button>
      </div>
    </dialog>
  );
}
