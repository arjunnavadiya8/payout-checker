import { ArrowRight, BellRing, CheckCircle2, CircleHelp, Clock, MessageSquareText, Send, Sparkles } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router";
import { post, useData } from "../api";
import { count, day, isZero, messageName } from "../format";
import type { ClaimRow, Overview as Data } from "../types";
import { Box, Button, Due, Loading, Money, Page, Problem, useAction, useMe, useNotice } from "../ui";

type Task = { key: string; Icon: typeof Send; title: string; text: ReactNode; action: ReactNode };

export function Overview() {
  const { data, error, reload } = useData<Data>("/overview");
  const { busy, error: problem, setError, run } = useAction();
  const { ai_name } = useMe();
  const notice = useNotice();
  if (error) return <Problem error={error} reload={reload} />;
  if (!data) return <Loading />;
  if (!data.uploads.length) return <Empty />;

  async function readNotes() {
    const done = await run("notes", () => post<{ notice: string; problem: string }>("/read-notes"));
    await reload();
    if (done?.problem) setError(done.problem);
    if (done?.notice) notice(done.notice);
  }

  const button = (to: string, label: string) => <Link to={to} className="btn">{label}<ArrowRight size={18} aria-hidden /></Link>;
  const claims = (rows: ClaimRow[], label: string) => (
    <ul className="mt-2 space-y-2">{rows.map((c) => <li key={c.id} className="flex flex-wrap items-center gap-2"><Link className="link" to={`/messages/${c.id}`}>{messageName(c.payout_id)}</Link><Due on={c.due} label={label} /></li>)}</ul>
  );
  const tasks: Task[] = [];
  if (data.unread) tasks.push({
    key: "notes", Icon: Sparkles, title: `Let AI read ${count(data.unread, "complaint note")}`,
    text: `It suggests who was at fault for each refund. The notes go to ${ai_name}, with phone numbers and emails hidden.`,
    action: <Button busy={busy === "notes"} onClick={readNotes}>{busy ? "Reading, up to a minute…" : "Read notes with AI"}</Button>,
  });
  if (data.answer) tasks.push({
    key: "answer", Icon: CircleHelp, title: `Answer ${count(data.answer, "question")}`, text: "Only you know what happened in these cases.",
    action: button("/cases?show=answer", "Answer now"),
  });
  if (data.messages.length) tasks.push({
    key: "messages", Icon: MessageSquareText, title: `Check ${count(data.messages.length, "message")}`,
    text: "Each claim is written for you. Read it, then approve it.", action: button("/messages", "Check messages"),
  });
  if (data.to_send.length) tasks.push({
    key: "send", Icon: Send, title: `Send ${count(data.to_send.length, "approved message")}`, text: claims(data.to_send, "Send by"),
    action: button(data.to_send.length === 1 ? `/messages/${data.to_send[0]!.id}` : "/messages", "Open"),
  });
  if (data.to_chase.length) tasks.push({
    key: "chase", Icon: BellRing, title: `Follow up on ${count(data.to_chase.length, "claim")}`, text: claims(data.to_chase, "Follow-up"),
    action: button(`/messages/${data.to_chase[0]!.id}`, "Open"),
  });
  if (data.waiting.length) tasks.push({
    key: "waiting", Icon: Clock, title: `Waiting on the platform for ${count(data.waiting.length, "claim")}`, text: claims(data.waiting, "Follow up"),
    action: <Link className="btn btn-plain" to={`/messages/${data.waiting[0]!.id}`}>Record a reply</Link>,
  });
  const [first, ...rest] = tasks;
  const track: [string, string][] = [["Ready to claim", data.found], ["Approved", data.totals.approved], ["Sent", data.totals.sent],
    ["Platform agreed", data.totals.agreed], ["In your bank", data.totals.recovered]];

  return (
    <Page title="Overview">
      {problem && <Box kind="bad">{problem}</Box>}
      <section aria-label="Next step" className="rounded-2xl bg-brand-dark p-6 text-white sm:p-8">
        {first ? (
          <div className="flex flex-col gap-5 sm:flex-row sm:items-center">
            <div className="min-w-0 flex-1">
              <p className="mb-1 font-medium text-white/80">Next step</p>
              <h2 className="text-2xl">{first.title}</h2>
              <div className="mt-1 max-w-xl text-white/85 [&_.link]:text-white">{first.text}</div>
            </div>
            <div className="[&_.btn]:border-white [&_.btn]:bg-white [&_.btn]:text-brand-dark [&_.btn:hover]:bg-mint">{first.action}</div>
          </div>
        ) : <div className="flex items-center gap-4"><CheckCircle2 size={32} aria-hidden /><div><h2>Nothing is waiting for you</h2><p className="text-white/85">Upload the next month when you have it.</p></div></div>}
      </section>

      <section aria-label="Your money" className="card">
        <ol className="grid gap-4 sm:grid-cols-5 sm:gap-0">
          {track.map(([label, amount], i) => (
            <li key={label} className="flex items-baseline justify-between gap-3 sm:block sm:border-l sm:border-line sm:px-4 sm:first:border-0 sm:first:pl-0">
              <span className="text-soft">{label}</span>
              <Money of={amount} className={`block text-xl ${isZero(amount) ? "text-soft" : i === 4 ? "text-brand" : ""}`} />
            </li>
          ))}
        </ol>
      </section>

      {rest.length > 0 && (
        <section>
          <h2 className="mb-3">After that</h2>
          <ul className="card divide-y divide-line py-0! sm:py-0!">
            {rest.map(({ key, Icon, title, text, action }) => (
              <li key={key} className="flex flex-col gap-4 py-5 sm:flex-row sm:items-center">
                <Icon className="hidden shrink-0 text-brand sm:block" aria-hidden />
                <div className="min-w-0 flex-1"><h3 className="font-semibold">{title}</h3><div className="text-soft">{text}</div></div>
                <div className="[&_.btn]:border-line [&_.btn]:bg-white [&_.btn]:text-brand [&_.btn:hover]:border-brand">{action}</div>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section>
        <h2 className="mb-3">Files checked</h2>
        <ul className="card divide-y divide-line py-1! sm:py-1!">
          {data.uploads.map((u) => (
            <li key={u.id} className="flex flex-wrap justify-between gap-x-6 py-3">
              <span>{count(u.orders, "order")}, {count(u.payout_lines, "payout line")}</span>
              <span className="text-soft">Checked as of {day(u.as_of)}</span>
            </li>
          ))}
        </ul>
      </section>
    </Page>
  );
}

const Empty = () => (
  <Page title="Check your first month" intro="Upload your sales list, payout report and bank statement. You will see what is missing in a few seconds.">
    <Link to="/upload" className="btn">Upload files<ArrowRight size={18} aria-hidden /></Link>
  </Page>
);
