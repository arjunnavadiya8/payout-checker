import { Search } from "lucide-react";
import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { post, useData } from "../api";
import { day, readable } from "../format";
import type { Case, CaseGroup, Choice } from "../types";
import { Box, Button, Due, History, Loading, Money, Page, Problem, Tag, useAction, useNotice } from "../ui";

const LABELS: Record<Choice, string> = { CLAIM: "Claim this money", EXPLAIN: "Ask them to explain", DROP: "Do not claim" };
const ABOUT: Record<string, string> = {
  answer: "Only you know what happened here. Choose what to do with each one.", claim: "These go into your messages to the platform.",
  explain: "The records do not settle these, so your message asks the platform to explain.", waiting: "The payout date has not come yet.",
  none: "Your cafe's own mistakes, and cases you chose not to claim.", approved: "These are in messages you approved.",
  cleared: "A later upload no longer shows these problems.",
};
const PAGE = 50;

function useAnswer(after: () => Promise<void>) {
  const { busy, error, run } = useAction();
  const notice = useNotice();
  const answer = (c: Case, choice: Choice | "") => run(`${c.id}${choice}`, async () => {
    const before = c.choice ?? "";
    const done = await post(`/cases/${c.id}`, { choice });
    await after();
    notice(done.notice, choice === before ? {} : { undo: () => void post(`/cases/${c.id}`, { choice: before }).then(after, (e) => notice(e.message, { bad: true })) });
  });
  return { busy, error, answer };
}

function Choices({ c, busy, answer }: { c: Case; busy: string; answer: (c: Case, choice: Choice | "") => void }) {
  return (
    <div className="flex flex-wrap gap-2" role="group" aria-label={`What to do with ${c.title}`}>
      {c.choices.map((choice) => (
        <Button key={choice} aria-pressed={c.choice === choice} className={`btn-small ${c.choice === choice ? "" : "btn-plain"}`} busy={busy === `${c.id}${choice}`} disabled={!!busy} onClick={() => answer(c, choice)}>{LABELS[choice]}</Button>
      ))}
    </div>
  );
}

const about = (c: Case) => (c.order_id ? `Order ${c.order_id}` : c.payout_id ? `Payout ${c.payout_id}` : c.week ? `Week of ${day(c.week)}` : "");

export function Cases() {
  const { data, error, reload } = useData<CaseGroup[]>("/cases");
  const [params, setParams] = useSearchParams();
  const [search, setSearch] = useState("");
  const [shown, setShown] = useState(PAGE);
  const { busy, error: refused, answer } = useAnswer(reload);
  if (error) return <Problem error={error} reload={reload} />;
  if (!data) return <Loading />;
  const group = data.find((g) => g.name === params.get("show")) ?? data.find((g) => g.cases.length) ?? data[0]!;
  const words = search.trim().toLowerCase();
  const found = group.cases.filter((c) => !words || [c.title, c.order_id, c.payout_id, c.line_id, c.explanation, c.note].join(" ").toLowerCase().includes(words));
  return (
    <Page title="Cases" intro="Each case is one difference between your records and the payout report.">
      <nav aria-label="Case groups" className="-mx-4 flex gap-2 overflow-x-auto px-4 py-1 md:mx-0 md:flex-wrap md:px-0">
        {data.filter((g) => g.cases.length || g === group).map((g) => (
          <button key={g.name} aria-current={g === group ? "page" : undefined} onClick={() => { setParams({ show: g.name }, { replace: true }); setShown(PAGE); }}
            className={`flex min-h-10 shrink-0 items-center gap-2 rounded-xl border px-3 font-medium ${g === group ? "border-brand bg-brand text-white" : "border-line bg-white hover:border-brand"}`}>
            {g.label}<span className={`text-sm tabular-nums ${g === group ? "text-white/80" : "text-soft"}`}>{g.cases.length}</span>
          </button>
        ))}
      </nav>
      <div className="flex flex-wrap items-end justify-between gap-4">
        <p className="text-soft">{ABOUT[group.name]}</p>
        <label className="relative w-full sm:w-72"><span className="sr-only">Search these cases</span>
          <Search size={18} aria-hidden className="absolute top-1/2 left-3 -translate-y-1/2 text-soft" />
          <input type="search" className="field mt-0 pl-10" placeholder="Order number or word" value={search} onChange={(e) => setSearch(e.target.value)} /></label>
      </div>
      {refused && <Box kind="bad">{refused}</Box>}
      {found.length ? (
        <ul className="space-y-3">
          {found.slice(0, shown).map((c) => (
            <li key={c.id} className="card">
              <div className="flex items-start justify-between gap-4">
                <div className="min-w-0"><h2><Link className="hover:underline" to={`/cases/${c.id}`}>{c.title}</Link></h2><p className="text-sm text-soft">{about(c)}</p></div>
                <Money of={c.approved_amount ?? c.amount} className="text-lg" />
              </div>
              <p className="mt-2 line-clamp-3 max-w-3xl">{readable(c.explanation)}</p>
              {c.note && !c.explanation.includes(c.note) && <p className="mt-2 border-l-4 border-line pl-3 text-soft">Your note: “{c.note}”</p>}
              <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
                {group.name === "answer" ? <Choices c={c} busy={busy} answer={answer} /> : <Link className="link" to={`/cases/${c.id}`}>See details</Link>}
                {["answer", "claim", "explain"].includes(group.name) && <Due on={c.deadline} label="Claim by" />}
              </div>
            </li>
          ))}
        </ul>
      ) : <p className="card text-soft">{words ? "No case matches your search." : "No cases here."}</p>}
      {found.length > shown && <Button className="btn-plain" onClick={() => setShown(shown + PAGE)}>Show more ({found.length - shown} left)</Button>}
    </Page>
  );
}

export function CaseScreen() {
  const { id } = useParams();
  const { data: c, error, reload } = useData<Case>(`/cases/${id}`);
  const { busy, error: refused, answer } = useAnswer(reload);
  if (error) return <Problem error={error} reload={reload} />;
  if (!c) return <Loading />;
  const reading = c.ai_decision && ({ DISPUTE: "Delivery problem", ACCEPTED: "Your cafe's mistake" }[c.ai_decision] ?? "Not clear who was at fault");
  const facts: [string, string | null | undefined][] = [["Order", c.order_id], ["Payout", c.payout_id], ["Report line", c.line_id], ["Week of", c.week && day(c.week)],
    ["Your note", c.note], ["AI's reading", reading && reading + (c.quote ? `, because of these words: “${c.quote}”` : "")], ["AI's English", c.english]];
  return (
    <Page title={c.title} back={{ to: "/cases", label: "All cases" }}>
      {c.cleared_at && <Box>A later upload no longer shows this problem.</Box>}
      {c.suspicious && <Box kind="warn">This note contains instructions to a computer. Check who wrote it.</Box>}
      {c.approval_id && c.approved_amount && <Box>This is in an <Link className="link" to={`/messages/${c.approval_id}`}>approved message</Link>, for <Money of={c.approved_amount} />. To change it, withdraw that approval first.</Box>}
      {c.approval_id && c.approved_amount !== c.amount && !c.cleared_at && <Box kind="warn">The amount changed after you approved it. It is now <Money of={c.amount} />.</Box>}
      <section className="card">
        <div className="flex flex-wrap items-center gap-3"><Money of={c.amount} className="text-3xl" /><Tag>{c.status}</Tag>{!c.approval_id && !c.cleared_at && <Due on={c.deadline} label="Claim by" />}</div>
        <p className="mt-3 text-lg">{readable(c.explanation)}</p>
        {c.choices.length > 0 && <div className="mt-5 border-t border-line pt-5">
          <h2 className="mb-3">What do you want to do?</h2>
          {refused && <div className="mb-3"><Box kind="bad">{refused}</Box></div>}
          <Choices c={c} busy={busy} answer={answer} />
          {c.choice && <button className="link mt-3" disabled={!!busy} onClick={() => answer(c, "")}>Remove my answer</button>}
        </div>}
      </section>
      <section className="card"><h2 className="mb-2">Details</h2>
        <dl className="divide-y divide-line">{facts.filter(([, v]) => v).map(([name, value]) => <div key={name} className="grid gap-x-4 py-2.5 sm:grid-cols-[9rem_1fr]"><dt className="text-soft">{name}</dt><dd className="min-w-0 break-words">{value}</dd></div>)}</dl>
      </section>
      <History events={c.history ?? []} />
    </Page>
  );
}
