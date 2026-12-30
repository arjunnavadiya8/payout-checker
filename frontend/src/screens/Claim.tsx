import { Check, Download, Sparkles } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { post, useData } from "../api";
import { count, day, isZero, messageName } from "../format";
import { type Answer, agreed, fromItem, type Said } from "../reply";
import type { Claim, ClaimItem, ClaimState } from "../types";
import { Box, Button, CopyButton, Due, History, Loading, Money, Page, Problem, useAction, useNotice, useToday, useUnsaved } from "../ui";

const STAGES: [ClaimState, string][] = [["send", "Send it"], ["reply", "Get a reply"], ["money", "Get the money"], ["done", "Finished"]];

export function ClaimScreen() {
  const { id } = useParams();
  const { data: claim, error, reload } = useData<Claim>(`/messages/${id}`);
  const { busy, error: refused, run } = useAction();
  const notice = useNotice();
  const navigate = useNavigate();
  if (error) return <Problem error={error} reload={reload} />;
  if (!claim) return <Loading />;
  const act: Act = (action, data) => run(action, async () => {
    const done = await post(`/messages/${id}/${action}`, data);
    notice(done.notice);
    if (action === "withdraw") navigate(`/messages/draft?payout=${encodeURIComponent(done.payout ?? "")}`);
    else await reload();
    return true as const;
  });
  const at = STAGES.findIndex(([s]) => s === claim.state);
  const parts = { claim, act, busy };
  return (
    <Page title={messageName(claim.payout_id)} back={{ to: "/messages", label: "All messages" }}>
      <ol className="card grid grid-cols-4 gap-2 py-4!" aria-label="Progress">
        {STAGES.map(([state, label], i) => (
          <li key={state} aria-current={i === at ? "step" : undefined} className={`flex flex-col items-center gap-1 text-center text-sm sm:text-base ${i === at ? "font-semibold" : "text-soft"}`}>
            <span className={`grid size-8 place-items-center rounded-full font-semibold ${i < at || claim.state === "done" ? "bg-brand text-white" : i === at ? "bg-mint text-brand-dark ring-2 ring-brand" : "bg-page"}`}>{i < at || claim.state === "done" ? <Check size={18} aria-label="Done" /> : i + 1}</span>{label}
          </li>
        ))}
      </ol>
      <dl className="card grid grid-cols-2 gap-4 sm:grid-cols-3">
        <div><dt className="text-soft">Claimed</dt><dd><Money of={claim.claimed} className="text-xl" /></dd></div>
        {claim.sent_on && <><div><dt className="text-soft">Platform agreed</dt><dd><Money of={claim.agreed} className="text-xl" /></dd></div>
          <div><dt className="text-soft">In your bank</dt><dd><Money of={claim.recovered} className="text-xl text-brand" /></dd></div></>}
      </dl>
      {refused && <Box kind="bad">{refused}</Box>}
      {claim.state === "send" ? <SendIt {...parts} /> : <>
        <Reminder {...parts} />
        <Replies key={claim.items.map((i) => `${i.agreed}/${i.reply_note}`).join()} {...parts} />
        {(!isZero(claim.agreed) || claim.receipts.length > 0) && <Received key={claim.owed} {...parts} />}
        <Sent key={claim.ticket} {...parts} />
      </>}
      <History events={claim.history} />
    </Page>
  );
}

type Act = (action: string, data?: Record<string, string | (string | number)[]>) => Promise<true | undefined>;
type Parts = { claim: Claim; act: Act; busy: string };

function SendIt({ claim, act, busy }: Parts) {
  const today = useToday();
  const [on, setOn] = useState(today);
  const [ticket, setTicket] = useState("");
  return (
    <section className="card space-y-6">
      <div className="flex flex-wrap items-center gap-3"><h2 className="flex-1">1. Copy this message and send it</h2><Due on={claim.due} label="Send by" /></div>
      <p className="-mt-4 text-soft">Paste it in the delivery app's partner support or in an email. This app has not sent it.</p>
      <pre className="letter max-h-96 overflow-y-auto rounded-xl border border-line bg-page p-4 whitespace-pre-wrap" tabIndex={0} aria-label="Approved message">{claim.text}</pre>
      <div className="flex flex-wrap gap-3"><CopyButton text={claim.text} />
        <a className="btn btn-plain" href={`/app/messages/${claim.id}/text`}><Download size={18} aria-hidden />Download</a>
        <Button className="btn-plain" busy={busy === "withdraw"} disabled={!!busy} onClick={() => act("withdraw")}>Edit it again</Button></div>
      <form className="space-y-4 border-t border-line pt-6" onSubmit={(e) => { e.preventDefault(); void act("sent", { sent_on: on, ticket }); }}>
        <h2>2. Then record it here</h2>
        <div className="grid gap-4 sm:grid-cols-2">
          <label className="label">Sent on<input type="date" className="field" required max={today} value={on} onChange={(e) => setOn(e.target.value)} /></label>
          <label className="label">Ticket number, if they gave one<input className="field" maxLength={300} value={ticket} onChange={(e) => setTicket(e.target.value)} /></label>
        </div>
        <Button type="submit" busy={busy === "sent"} disabled={!!busy}>I have sent it</Button>
      </form>
    </section>
  );
}

function Reminder({ claim, act, busy }: Parts) {
  const today = useToday();
  if (claim.state === "done") return <Box kind="good">{isZero(claim.recovered) ? "This claim is finished. The platform will not pay for it." : <>This claim is finished. <Money of={claim.recovered} /> reached your bank.</>}</Box>;
  const late = claim.due! <= today;
  return (
    <Box kind={late ? "warn" : "info"}>
      <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
        <p className="flex-1 basis-64">{claim.state === "reply" ? `${count(claim.unanswered, "item has", "items have")} no reply yet. ` : <>The platform agreed to pay <Money of={claim.owed} /> more than you have received. </>}
          {late ? "Follow up with the platform now." : `Follow up on ${day(claim.due!)} if you hear nothing.`}</p>
        <Button className="btn-plain btn-small" busy={busy === "followed-up"} disabled={!!busy} onClick={() => act("followed-up")}>I followed up today</Button>
      </div>
    </Box>
  );
}

const SAID: [Said, string][] = [["none", "No reply yet"], ["full", "Will pay in full"], ["part", "Will pay part"], ["refused", "Refused"]];

function Replies({ claim, act, busy }: Parts) {
  const saved = claim.items.map(fromItem);
  const [answers, setAnswers] = useState(saved);
  const [leaving, setLeaving] = useState(false);
  const navigate = useNavigate();
  const changed = JSON.stringify(answers) !== JSON.stringify(saved);
  useUnsaved(changed && !leaving);
  const set = (i: number, change: Partial<Answer>) => setAnswers(answers.map((a, n) => (n === i ? { ...a, ...change } : a)));
  const save = () => act("reply", {
    case: claim.items.map((i) => i.case_id), agreed: answers.map((a, n) => agreed(a, claim.items[n]!)), note: answers.map((a) => a.note),
  });
  async function check(item: ClaimItem) {
    if (changed) {
      setLeaving(true);
      if (!(await save())) return setLeaving(false);
    }
    navigate(`/messages/${claim.id}/check/${item.case_id}`);
  }
  return (
    <section className="card">
      <h2>What did the platform say?</h2>
      <p className="text-soft">Record its answer for each item.</p>
      <ul className="mt-4 divide-y divide-line border-t border-line">
        {claim.items.map((item, i) => {
          const a = answers[i]!, open = item.checks.find((k) => k.status !== "DECIDED"), name = `${item.title} ${item.order_id || item.line_id}`;
          return (
            <li key={item.case_id} className="py-5">
              <div className="flex justify-between gap-4"><span><Link className="link" to={`/cases/${item.case_id}`}>{item.title}</Link><span className="hint">{item.order_id || item.line_id}</span></span><Money of={item.amount} /></div>
              <fieldset className="mt-3"><legend className="sr-only">Reply for {name}</legend>
                <div className="flex flex-wrap gap-2">{SAID.map(([said, label]) => (
                  <label key={said} className={`flex min-h-10 cursor-pointer items-center rounded-xl border px-3 text-sm font-medium has-focus-visible:outline-3 has-focus-visible:outline-offset-2 has-focus-visible:outline-[#e0a100] ${a.said === said ? "border-brand bg-mint text-brand-dark" : "border-line hover:border-brand"}`}>
                    <input type="radio" className="sr-only" name={`said-${item.case_id}`} checked={a.said === said} onChange={() => set(i, { said })} />{label}</label>))}</div>
              </fieldset>
              {a.said !== "none" && <div className="mt-3 grid gap-3 sm:grid-cols-[10rem_1fr]">
                {a.said === "part" && <label className="label text-sm">Amount in ₹<input className="field" inputMode="decimal" value={a.part} onChange={(e) => set(i, { part: e.target.value })} /></label>}
                <label className={`label text-sm ${a.said === "part" ? "" : "sm:col-span-2"}`}>What they wrote (optional)<input className="field" maxLength={300} value={a.note} onChange={(e) => set(i, { note: e.target.value })} /></label>
              </div>}
              {(a.said === "refused" || open) && <div className="mt-3 flex flex-wrap items-center gap-3">
                {open ? <Link className="btn btn-small" to={`/checks/${open.id}`}><Sparkles size={16} aria-hidden />{{ QUESTION: "AI has a question for you", READY: "See what AI found" }[open.status as string] ?? "Continue the AI check"}</Link>
                  : <Button className="btn-plain btn-small" disabled={!!busy} onClick={() => check(item)}><Sparkles size={16} aria-hidden />Is this refusal right? Check with AI</Button>}
              </div>}
              {item.checks.filter((k) => k.status === "DECIDED").map((k) => <p key={k.id} className="mt-2 text-sm"><Link className="link" to={`/checks/${k.id}`}>{k.decision === "ACCEPT" ? "You accepted the refusal" : "You challenged a refusal"}</Link></p>)}
            </li>
          );
        })}
      </ul>
      <Button busy={busy === "reply"} disabled={!!busy || !changed} onClick={save}>Save the reply</Button>
    </section>
  );
}

function Received({ claim, act, busy }: Parts) {
  const today = useToday();
  const [amount, setAmount] = useState(isZero(claim.owed) ? "" : claim.owed);
  const [on, setOn] = useState(today);
  const [reference, setReference] = useState("");
  return (
    <section className="card">
      <h2>Money received</h2>
      <p className="text-soft">Record a payment only after you see it in your bank account.</p>
      {claim.receipts.length > 0 && <ul className="mt-4 divide-y divide-line border-y border-line">{claim.receipts.map((r) => (
        <li key={r.id} className="flex flex-wrap items-center gap-x-6 gap-y-1 py-3"><Money of={r.amount} /><span className="flex-1 text-soft">{day(r.received_on)}{r.reference && `, ${r.reference}`}</span>
          <button className="link" disabled={!!busy} onClick={() => act(`received/${r.id}/remove`)}>Remove</button></li>))}</ul>}
      <form className="mt-5 grid items-end gap-4 sm:grid-cols-3" onSubmit={(e) => { e.preventDefault(); void act("received", { amount, received_on: on, reference }); }}>
        <label className="label">Amount in ₹<input className="field" inputMode="decimal" required value={amount} onChange={(e) => setAmount(e.target.value)} /></label>
        <label className="label">Received on<input type="date" className="field" required min={claim.sent_on!} max={today} value={on} onChange={(e) => setOn(e.target.value)} /></label>
        <label className="label">Bank reference (UTR)<input className="field" maxLength={300} value={reference} onChange={(e) => setReference(e.target.value)} /></label>
        <Button type="submit" className="justify-self-start" busy={busy === "received"} disabled={!!busy}>Record payment</Button>
      </form>
    </section>
  );
}

function Sent({ claim, act, busy }: Parts) {
  const [ticket, setTicket] = useState(claim.ticket);
  return (
    <details className="card">
      <summary className="cursor-pointer font-semibold">The message you sent on {day(claim.sent_on!)}</summary>
      <form className="mt-4 flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); void act("ticket", { ticket }); }}>
        <label className="label flex-1 basis-60">Ticket number<input className="field" maxLength={300} value={ticket} onChange={(e) => setTicket(e.target.value)} /></label>
        <Button type="submit" className="btn-plain" busy={busy === "ticket"} disabled={!!busy || ticket === claim.ticket}>Save</Button>
      </form>
      <pre className="letter my-4 rounded-xl border border-line bg-page p-4 whitespace-pre-wrap">{claim.text}</pre>
      <div className="flex flex-wrap items-center gap-4"><CopyButton text={claim.text} className="btn-plain" />
        {claim.can_undo_sent && <button className="link" disabled={!!busy} onClick={() => act("not-sent")}>I have not sent it after all</button>}</div>
    </details>
  );
}
