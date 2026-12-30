import { useState } from "react";
import { useNavigate, useParams } from "react-router";
import { post, Refusal, useData } from "../api";
import type { Check, NewCheck as Start } from "../types";
import { readable } from "../format";
import { Box, Button, CopyButton, Loading, Money, Page, Problem, Tag, useAction, useGo, useMe, useNotice } from "../ui";

export function NewCheck() {
  const { id, caseId } = useParams();
  const { data, error, reload } = useData<Start>(`/messages/${id}/check/${caseId}`);
  if (error) return <Problem error={error} reload={reload} />;
  if (!data) return <Loading />;
  return <StartForm item={data} address={`/messages/${id}/check/${caseId}`} back={`/messages/${id}`} />;
}

function StartForm({ item, address, back }: { item: Start; address: string; back: string }) {
  const [reply, setReply] = useState(item.reply);
  const { busy, error, run } = useAction();
  const { ai_name } = useMe();
  const go = useGo();
  const navigate = useNavigate();
  const start = () => run("start", () => go(address, { reply }).catch((e) => {
    if (e instanceof Refusal && typeof e.body.go === "string") return navigate(e.body.go); // it was saved, so it can be continued there
    throw e;
  }));
  return (
    <Page title="Is this refusal right?" back={{ to: back, label: "Back to the message" }}
      intro={<>{item.title} {item.order_id || item.line_id}, <Money of={item.amount} /></>}>
      {error && <Box kind="bad">{error}</Box>}
      <form className="card space-y-5" onSubmit={(e) => { e.preventDefault(); void start(); }}>
        {item.is_sample && <Box>A sample refusal is filled in. Use it, or write your own.</Box>}
        <label className="label">What did the platform write about this item?
          <textarea className="field min-h-36" maxLength={5000} required value={reply} onChange={(e) => setReply(e.target.value)} /></label>
        <Button type="submit" busy={!!busy}>{busy ? "Comparing it with your records…" : "Check with AI"}</Button>
        <p className="text-sm text-soft">AI compares it with your records and suggests what to do. You decide. This sends the reply, related amounts and your note to {ai_name}, with phone numbers and emails hidden. It usually takes under a minute.</p>
      </form>
    </Page>
  );
}

const SUGGESTS = { ACCEPT: "The refusal looks right", CHALLENGE: "Challenge this refusal", UNSURE: "Your records cannot settle it" };

export function CheckScreen() {
  const { id } = useParams();
  const { data, error, reload } = useData<Check>(`/checks/${id}`);
  if (error) return <Problem error={error} reload={reload} />;
  if (!data) return <Loading />;
  return <CheckBody key={data.status + data.message} check={data} reload={reload} />;
}

function CheckBody({ check, reload }: { check: Check; reload: () => Promise<void> }) {
  const [answer, setAnswer] = useState("");
  const [text, setText] = useState(check.message);
  const { busy, error, run } = useAction();
  const { ai_name } = useMe();
  const go = useGo();
  const notice = useNotice();
  const at = `/checks/${check.id}`;
  const goOn = (action: string, data = {}) => run(action, async () => {
    try {
      const done = await post(`${at}/${action}`, data);
      if (done.notice) notice(done.notice);
    } finally {
      await reload();
    }
  });
  const title = check.status === "QUESTION" ? "AI has one question for you" : check.status === "RUNNING" ? "The check is not finished"
    : check.status === "DECIDED" ? (check.decision === "ACCEPT" ? "You accepted the refusal" : "You challenged the refusal") : SUGGESTS[check.result.suggestion ?? "UNSURE"];
  return (
    <Page title={title} back={{ to: `/messages/${check.approval_id}`, label: "Back to the message" }}>
      {error && <Box kind="bad">{error}</Box>}
      {check.status === "QUESTION" && <form className="card space-y-4" onSubmit={(e) => { e.preventDefault(); void goOn("answer", { text: answer }); }}>
        <p className="text-lg font-semibold">{check.question}</p>
        <label className="label">Your answer<span className="hint">If you do not know, say so. It goes to {ai_name}, not to the platform.</span>
          <textarea className="field min-h-24" maxLength={500} required value={answer} onChange={(e) => setAnswer(e.target.value)} /></label>
        <Button type="submit" busy={!!busy}>Answer and continue</Button>
      </form>}
      {check.status === "RUNNING" && <section className="card space-y-4"><p>{check.problem || "The check stopped before it finished."} The steps already done are saved.</p><Button busy={busy === "continue"} disabled={!!busy} onClick={() => goOn("continue")}>Continue</Button></section>}
      {check.result.reason && <section className="card"><p className="text-soft">Why</p><p className="text-lg">{readable(check.result.reason)}</p></section>}
      {check.status === "READY" && check.result.suggestion === "ACCEPT" && check.ai_decision === "DISPUTE" &&
        <Box kind="warn">Careful: AI read your note earlier as a delivery problem, which the platform should pay for. Read your note before you accept.</Box>}
      <div className="grid items-start gap-6 md:grid-cols-2">
        <section className="card"><h2 className="mb-2">The platform wrote</h2><p className="break-words whitespace-pre-wrap">{check.reply}</p></section>
        {check.evidence.length > 0 && <section className="card"><h2 className="mb-2">Your records show</h2>
          <ul className="space-y-3">{check.evidence.map((e) => <li key={e.id}>{readable(e.fact)} {check.result.evidence?.includes(e.id) && <Tag kind="good">Used by AI</Tag>} {e.private && <Tag>Private, not in the message</Tag>}</li>)}</ul></section>}
      </div>
      {check.status === "READY" && <>
        <section className="card space-y-4">
          <h2>Challenge it</h2>
          <label className="label">Reply to the platform<span className="hint">Add anything that helps, such as a photo. Copy it, send it yourself, then click the second button.</span>
            <textarea className="field letter mt-2 min-h-80" maxLength={20000} value={text} onChange={(e) => setText(e.target.value)} /></label>
          <div className="flex flex-wrap gap-3"><CopyButton text={text} className="btn-plain" /><Button busy={busy === "CHALLENGE"} disabled={!!busy} onClick={() => run("CHALLENGE", () => go(`${at}/decide`, { decision: "CHALLENGE", text }))}>I have sent this challenge</Button></div>
        </section>
        <section className="card flex flex-wrap items-center gap-4"><div className="flex-1 basis-64"><h2>Or accept the refusal</h2><p className="text-soft">This records that the platform will pay nothing for this item.</p></div>
          <Button className="btn-plain" busy={busy === "ACCEPT"} disabled={!!busy} onClick={() => run("ACCEPT", () => go(`${at}/decide`, { decision: "ACCEPT" }))}>Accept the refusal</Button></section>
      </>}
      {check.status === "DECIDED" && check.message && <section className="card"><h2 className="mb-2">What you sent</h2><pre className="letter whitespace-pre-wrap">{check.message}</pre></section>}
      {check.steps.length > 0 && <details className="card"><summary className="cursor-pointer font-semibold">What the AI looked up</summary><ol className="mt-3 list-decimal space-y-1 pl-5">{check.steps.map((s, i) => <li key={i}>{s}</li>)}</ol></details>}
      {check.status !== "DECIDED" && <button className="link" disabled={!!busy} onClick={() => run("discard", () => go(`${at}/discard`))}>Delete this check</button>}
    </Page>
  );
}
