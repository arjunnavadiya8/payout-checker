import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { get, post, useData } from "../api";
import { messageName, readable } from "../format";
import type { Message } from "../types";
import { Box, Button, Confirm, Loading, Money, Page, Problem, useAction, useGo, useNotice, useUnsaved } from "../ui";

export function Draft() {
  const payout = useSearchParams()[0].get("payout") ?? "";
  const address = `/messages/draft?payout=${encodeURIComponent(payout)}`;
  const { data, error, reload } = useData<Message>(address);
  if (error) return <Problem error={error} reload={reload} />;
  if (!data) return <Loading />;
  return <Editor key={payout} address={address} loaded={data} />;
}

/** The owner approves exactly the version on this screen. `basis` names that version, so a change behind the
 *  owner's back is refused by the backend. It is replaced here only together with a visible warning. */
function Editor({ address, loaded }: { address: string; loaded: Message }) {
  const [message, setMessage] = useState(loaded);
  const [text, setText] = useState(loaded.text);
  const [conflict, setConflict] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const { busy, error, run, setError } = useAction();
  const go = useGo();
  const notice = useNotice();
  const same = (a: string, b: string) => a.trim() === b.trim();
  useUnsaved(!leaving && !same(text, message.text));

  async function send(action: string) {
    await run(action, async () => {
      const data = { action, basis: message.basis, text };
      try {
        if (action === "approve" || action === "reject") {
          await go(address, data);
          return;
        }
        const done = await post(address, data);
        const fresh = await get<Message>(address);
        setMessage(fresh);
        setText(fresh.text);
        setConflict(false);
        notice(done.notice);
      } catch (e) {
        setLeaving(false);
        const fresh = await get<Message>(address).catch(() => null);
        if (fresh && fresh.basis !== message.basis) {
          setConflict(true);
          setMessage(fresh);
        }
        throw e;
      }
    });
    setRejecting(false);
  }
  const leave = (action: string) => { setLeaving(true); setTimeout(() => void send(action)); }; // so the unsaved warning is off first

  return (
    <Page title={messageName(message.payout_id)} back={{ to: "/messages", label: "All messages" }}>
      {error && <Box kind="bad">{error}</Box>}
      {message.stale && !error && <Box kind="warn">The cases changed after you wrote this. Compare it with the new draft below. Then update your text and approve it, or rebuild the message.</Box>}
      {message.warnings.map((w) => <Box key={w} kind="warn">{readable(w)}</Box>)}
      <div className="grid items-start gap-6 lg:grid-cols-[1fr_19rem]">
        <section className="card">
          <label className="label">Message to the platform
            <span className="hint">You can change anything here before you approve it.</span>
            <textarea className="field letter mt-3 min-h-[28rem]" maxLength={20000} value={text} onChange={(e) => { setText(e.target.value); setError(""); }} />
          </label>
          <div className="mt-5 flex flex-wrap gap-3">
            <Button busy={busy === "approve"} disabled={!!busy} onClick={() => leave("approve")}>Approve message</Button>
            <Button className="btn-plain" busy={busy === "save"} disabled={!!busy || same(text, message.text)} onClick={() => send("save")}>Save for later</Button>
            {message.edited && <Button className="btn-plain" busy={busy === "reset"} disabled={!!busy} onClick={() => send("reset")}>Undo my changes</Button>}
          </div>
          <p className="mt-3 text-sm text-soft">Approving does not send it.</p>
        </section>
        <div className="space-y-6">
          <section className="card">
            <p className="text-soft">This message claims</p><Money of={message.total} className="text-3xl" />
            <ul className="mt-4 divide-y divide-line border-t border-line">{message.cases.map((c) => (
              <li key={c.id} className="flex justify-between gap-3 py-2.5"><span className="min-w-0"><Link className="link" to={`/cases/${c.id}`}>{c.title}</Link><span className="hint">{c.order_id || c.line_id}{c.decision === "NEED_INFO" && " (asks for an explanation)"}</span></span><Money of={c.amount} /></li>))}</ul>
          </section>
          {message.checks.length > 0 && <section className="card"><h2 className="mb-2">Before you approve</h2><ul className="list-disc space-y-2 pl-5">{message.checks.map((c) => <li key={c}>{readable(c)}</li>)}</ul></section>}
          <Button className="btn-danger w-full" disabled={!!busy} onClick={() => setRejecting(true)}>Do not claim any of these</Button>
        </div>
      </div>
      {(message.stale || conflict) && <section className="card"><h2 className="mb-3">New draft</h2><pre className="letter whitespace-pre-wrap">{message.draft}</pre></section>}
      {rejecting && <Confirm title="Claim nothing for this payout?" yes="Do not claim" busy={busy === "reject"} onNo={() => setRejecting(false)} onYes={() => leave("reject")}>All {message.cases.length} items will be marked as not claiming. You can change each one back later under Cases.</Confirm>}
    </Page>
  );
}
