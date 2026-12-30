import { ChevronRight } from "lucide-react";
import { Link } from "react-router";
import { useData } from "../api";
import { count, isZero, messageName } from "../format";
import type { ClaimRow, ClaimState, MessageRow } from "../types";
import { Due, Loading, Money, Page, Problem, Tag } from "../ui";

export const STATES: Record<ClaimState, string> = { send: "Ready to send", reply: "Waiting for a reply", money: "Waiting for the money", done: "Finished" };

const row = "card flex items-center gap-4 py-4! hover:border-brand";

export function Messages() {
  const { data, error, reload } = useData<{ to_check: MessageRow[]; claims: ClaimRow[] }>("/messages");
  if (error) return <Problem error={error} reload={reload} />;
  if (!data) return <Loading />;
  return (
    <Page title="Messages" intro="One message per payout. This app never sends anything: you approve a message, copy it, and send it yourself.">
      <section>
        <h2 className="mb-3">To check</h2>
        {data.to_check.length ? <ul className="space-y-3">{data.to_check.map((m) => (
          <li key={m.payout_id}><Link className={row} to={`/messages/draft?payout=${encodeURIComponent(m.payout_id)}`}>
            <span className="min-w-0 flex-1"><span className="block font-semibold">{messageName(m.payout_id)}</span>
              <span className="mt-1 flex flex-wrap items-center gap-2 text-soft">{count(m.items, "item")}{m.stale ? <Tag kind="warn">Cases changed, check again</Tag> : m.edited ? <Tag>Edited by you</Tag> : null}</span></span>
            <Money of={m.total} className="text-lg" /><ChevronRight className="shrink-0 text-soft" aria-hidden />
          </Link></li>))}</ul> : <p className="card text-soft">No messages are waiting.</p>}
      </section>
      <section>
        <h2 className="mb-3">Approved</h2>
        {data.claims.length ? <ul className="space-y-3">{data.claims.map((c) => (
          <li key={c.id}><Link className={row} to={`/messages/${c.id}`}>
            <span className="min-w-0 flex-1"><span className="block font-semibold">{messageName(c.payout_id)}</span>
              <span className="mt-1 flex flex-wrap items-center gap-2"><Tag kind={c.state === "done" ? "good" : "plain"}>{STATES[c.state]}</Tag><Due on={c.due} label={c.state === "send" ? "Send by" : "Follow up"} /></span></span>
            <span className="text-right"><Money of={c.claimed} className="block text-lg" />{!isZero(c.recovered) && <span className="block text-sm text-brand"><Money of={c.recovered} /> in bank</span>}</span>
            <ChevronRight className="shrink-0 text-soft" aria-hidden />
          </Link></li>))}</ul> : <p className="card text-soft">Nothing approved yet.</p>}
      </section>
    </Page>
  );
}
