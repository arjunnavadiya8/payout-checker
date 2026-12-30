import { CheckCircle2, FileUp, Plus, X } from "lucide-react";
import { type FormEvent, useContext, useState } from "react";
import { useNavigate } from "react-router";
import { post, Refusal, useData } from "../api";
import { CONTRACT, type Discounts, type FileName, fromOffers, fromTerms, guess, NEW_OFFER, type Offer, toTerms } from "../files";
import type { UploadInfo } from "../types";
import { Box, Button, Loading, MeContext, Page, Problem, useAction, useGo, useMe, useToday } from "../ui";

const FILES: { name: FileName; label: string; hint: string; optional?: boolean }[] = [
  { name: "pos_orders", label: "Sales list", hint: "Orders from your billing system" },
  { name: "payout_report", label: "Payout report", hint: "From the delivery app" },
  { name: "bank_statement", label: "Bank statement", hint: "For the same weeks" },
  { name: "owner_records", label: "Complaint notes and ad approvals", hint: "If you keep them", optional: true },
];
const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

export function Upload() {
  const { data, error, reload } = useData<UploadInfo>("/upload");
  const sample = useMe().user!.sample;
  if (error) return <Problem error={error} reload={reload} />;
  if (!data) return <Loading />;
  return sample ? <SampleCopy /> : <UploadForm info={data} />;
}

function SampleCopy() {
  const { refresh } = useContext(MeContext);
  const { busy, error, run } = useAction();
  const navigate = useNavigate();
  const start = () => run("start", async () => { await post("/demo", { own_files: true }); await refresh(); navigate("/upload"); });
  return (
    <Page title="Check your own files" intro="This copy holds the sample month. Your files go into a separate, empty copy.">
      {error && <Box kind="bad">{error}</Box>}
      <Box>Starting an empty copy closes this one, including anything you approved in it.</Box>
      <Button busy={!!busy} onClick={start}>Start an empty copy</Button>
    </Page>
  );
}

function UploadForm({ info }: { info: UploadInfo }) {
  const { is_demo } = useMe();
  const today = useToday();
  const go = useGo();
  const { busy, error, setError, run } = useAction();
  const [files, setFiles] = useState<Partial<Record<FileName, File>>>({});
  const [contract, setContract] = useState(() => fromTerms(info.terms));
  const [discounts, setDiscounts] = useState(() => fromOffers(info.terms));
  const [asOf, setAsOf] = useState(today);
  const [agreed, setAgreed] = useState(false);
  const [over, setOver] = useState(false);
  const [unknownFiles, setUnknownFiles] = useState<string[]>([]);
  const [map, setMap] = useState<Record<string, string>>({}); // our column -> the column in the owner's file
  const [match, setMatch] = useState<{ missing: string[]; unknown: string[] }>();

  function add(list: FileList | null) {
    const found = { ...files }, lost: string[] = [];
    for (const f of list ?? []) {
      const name = guess(f.name);
      if (name) found[name] = f; else lost.push(f.name);
    }
    if (found.payout_report !== files.payout_report) { setMap({}); setMatch(undefined); }
    setFiles(found); setUnknownFiles(lost); setError("");
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    const missing = FILES.filter((f) => !f.optional && !files[f.name]).map((f) => f.label.toLowerCase());
    if (missing.length) return setError(`Please add your ${missing.join(", ")}.`);
    if (info.max_bytes && Object.values(files).reduce((sum, f) => sum + f.size, 0) > info.max_bytes)
      return setError(`These files are larger than ${info.max_bytes / 1_000_000} MB together, which is the demo's limit. Try one month.`);
    void run("upload", async () => {
      const terms = files.contract_terms ?? new File([JSON.stringify(toTerms(contract, asOf, info.terms, discounts))], "contract_terms.json");
      try {
        await go("/upload", { ...files, contract_terms: terms, as_of: asOf, column_map: Object.entries(map).filter(([, theirs]) => theirs).map(([ours, theirs]) => `${theirs}=${ours}`) });
      } catch (e) {
        const { missing, unknown, file } = (e as Refusal).body ?? {};
        const canMatch = file === "payout_report.csv" && (missing as string[]).length > 0 && (unknown as string[]).length > 0;
        if (canMatch) setMatch({ missing: missing as string[], unknown: unknown as string[] });
        throw e;
      } finally {
        window.scrollTo({ top: 0 });
      }
    });
  }
  const text = (key: string, value: string) => setContract({ ...contract, [key]: value });
  const matching = match && [...new Set([...Object.keys(map), ...match.missing])];
  const theirs = match && [...new Set([...Object.values(map).filter(Boolean), ...match.unknown])];

  return (
    <Page title="Upload one month" intro="Use whole payout weeks. Sending the same files again is safe.">
      {error && <Box kind="bad">{error}</Box>}
      {is_demo && <Box kind="warn"><strong>Remove customer names, phone numbers and addresses first.</strong> This is a public demo on free services, so do not upload anything confidential.{" "}
        <a className="link" href="/app/sample-files.zip">Download sample files</a> to see the columns it needs. For those, set the check date to 3 December 2026.</Box>}
      <form className="space-y-6" onSubmit={submit}>
        {matching && theirs && <section className="card border-warn/40">
          <h2>Match the columns in your payout report</h2><p className="mb-4 text-soft">Your file uses other names. Choose which of your columns holds each amount.</p>
          <div className="grid gap-4 sm:grid-cols-2">{matching.map((ours) => (
            <label key={ours} className="label">{ours.replaceAll("_", " ")}
              <select aria-label={ours.replaceAll("_", " ")} className="field" value={map[ours] ?? ""} onChange={(e) => setMap({ ...map, [ours]: e.target.value })}><option value="">Not chosen</option>{theirs.map((t) => <option key={t}>{t}</option>)}</select></label>))}</div>
        </section>}
        <section className="card">
          <h2>1. Your files</h2>
          <label onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={(e) => { e.preventDefault(); setOver(false); add(e.dataTransfer.files); }}
            className={`mt-4 flex cursor-pointer flex-col items-center gap-2 rounded-2xl border-2 border-dashed px-4 py-8 text-center has-focus-visible:outline-3 has-focus-visible:outline-[#e0a100] ${over ? "border-brand bg-mint" : "border-[#8a9690] hover:border-brand hover:bg-page"}`}>
            <FileUp className="text-brand" size={32} aria-hidden /><span className="font-semibold">Drop all your files here, or click to choose them</span><span className="text-soft">Excel (.xlsx) or CSV files</span>
            <input type="file" multiple accept=".csv,.xlsx,.xls,.json" className="sr-only" onChange={(e) => { add(e.target.files); e.target.value = ""; }} />
          </label>
          {unknownFiles.length > 0 && <div className="mt-4"><Box kind="warn">Could not tell what this is: {unknownFiles.join(", ")}. If it is an Excel or CSV file, choose it in the right place below.</Box></div>}
          <ul className="mt-4 grid gap-3 sm:grid-cols-2">{FILES.map(({ name, label, hint, optional }) => (
            <li key={name}><label className={`flex h-full cursor-pointer items-center gap-3 rounded-xl border p-4 has-focus-visible:outline-3 has-focus-visible:outline-[#e0a100] ${files[name] ? "border-brand bg-mint" : "border-line hover:border-brand"}`}>
              <span className="min-w-0 flex-1"><span className="block font-semibold">{label}{optional && <span className="font-normal text-soft"> (optional)</span>}</span><span className="block truncate text-sm text-soft">{files[name]?.name ?? hint}</span></span>
              {files[name] ? <CheckCircle2 className="shrink-0 text-brand" aria-label="Added" /> : <span className="link text-sm">Choose</span>}
              <input type="file" accept=".csv,.xlsx,.xls" className="sr-only" onChange={(e) => { const f = e.target.files?.[0]; if (f) { setFiles({ ...files, [name]: f }); setError(""); if (name === "payout_report") { setMap({}); setMatch(undefined); } } e.target.value = ""; }} />
            </label></li>))}</ul>
        </section>
        <section className="card">
          <h2>2. Your contract</h2>
          {files.contract_terms ? <p className="mt-2">Using <strong>{files.contract_terms.name}</strong>. <button type="button" className="link" onClick={() => setFiles({ ...files, contract_terms: undefined })}>Type it in instead</button></p> : <>
            <p className="text-soft">{info.terms ? "Filled in from last time. Change anything that is different." : "You will find these in your agreement with the delivery app."}</p>
            <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {CONTRACT.map(({ key, label, unit }) => <label key={key} className="label">{label}, {unit}
                <input className="field" required inputMode="decimal" pattern={unit === "%" ? "\\d{1,2}(\\.\\d{1,4})?" : "\\d{1,3}"} title={unit === "%" ? "A percentage, such as 22 or 0.1" : "A number of days"} value={contract[key]} onChange={(e) => text(key, e.target.value)} /></label>)}
              <label className="label">Payout week starts on<select aria-label="Payout week starts on" className="field" value={contract.cycle_start_weekday} onChange={(e) => text("cycle_start_weekday", e.target.value)}>{DAYS.map((d) => <option key={d}>{d}</option>)}</select></label>
              <label className="label">Cafe name<input className="field" maxLength={100} value={contract.cafe_name} onChange={(e) => text("cafe_name", e.target.value)} /></label>
              <label className="label">Delivery app<input className="field" maxLength={100} value={contract.platform} onChange={(e) => text("platform", e.target.value)} /></label>
              <label className="label">Your restaurant ID<input className="field" maxLength={100} value={contract.restaurant_id} onChange={(e) => text("restaurant_id", e.target.value)} /></label>
            </div>
            <DiscountQuestion value={discounts} onChange={setDiscounts} /></>}
        </section>
        <section className="card space-y-5">
          <label className="label sm:max-w-sm">Check as of<span className="hint">Payouts due after this date are not treated as missing.</span><input type="date" className="field" required value={asOf} onChange={(e) => setAsOf(e.target.value)} /></label>
          {is_demo && <label className="flex items-start gap-3"><input type="checkbox" className="mt-1 size-5 shrink-0 accent-brand" required checked={agreed} onChange={(e) => setAgreed(e.target.checked)} /><span>I may use these files, and I removed personal details from them.</span></label>}
          <Button type="submit" busy={!!busy}>{busy ? "Checking…" : "Check my files"}</Button>
          {info.uploads_allowed && <p className="text-sm text-soft">Up to {info.uploads_allowed} uploads per demo copy.</p>}
        </section>
      </form>
    </Page>
  );
}

const ANSWERS = [["some", "I agreed to these"], ["none", "I did not agree to any"], ["skip", "Not sure, do not check discounts"]] as const;

function DiscountQuestion({ value, onChange }: { value: Discounts; onChange: (value: Discounts) => void }) {
  const { answer, offers } = value;
  const edit = (n: number, change: Partial<Offer>) => onChange({ answer, offers: offers.map((o, i) => (i === n ? { ...o, ...change } : o)) });
  return (
    <fieldset className="mt-6 border-t border-line pt-5">
      <legend className="float-left w-full font-semibold">Which discounts did you agree to pay for?</legend>
      <p className="clear-both text-soft">The app may run others, or keep one on after it should end. This finds them.</p>
      <div className="mt-3 flex flex-col gap-x-6 gap-y-3 sm:flex-row sm:flex-wrap">{ANSWERS.map(([name, label]) => (
        <label key={name} className="flex items-center gap-2"><input type="radio" name="discounts" className="size-5 shrink-0 accent-brand" checked={answer === name}
          onChange={() => onChange({ answer: name, offers: name === "some" && !offers.length ? [NEW_OFFER] : offers })} />{label}</label>))}</div>
      {answer === "some" && <div className="mt-4 space-y-4">
        {offers.map((o, n) => (
          <div key={n} role="group" aria-label={`Discount ${n + 1}`} className="grid gap-4 rounded-xl border border-line p-4 sm:grid-cols-2 lg:grid-cols-4">
            <label className="label">Your share, %<input className="field" required inputMode="decimal" pattern="100|\d{1,2}(\.\d{1,4})?" title="A percentage, such as 10" value={o.percent} onChange={(e) => edit(n, { percent: e.target.value })} /></label>
            <label className="label">Up to, ₹ per order<input className="field" inputMode="decimal" pattern="\d{1,5}(\.\d{1,2})?" title="An amount, such as 100" placeholder="No limit" value={o.max} onChange={(e) => edit(n, { max: e.target.value })} /></label>
            <label className="label">First day<input type="date" className="field" required value={o.from} onChange={(e) => edit(n, { from: e.target.value })} /></label>
            <label className="label">Last day<input type="date" className="field" min={o.from} value={o.to} onChange={(e) => edit(n, { to: e.target.value })} /></label>
            {offers.length > 1 && <button type="button" className="link flex items-center gap-1 justify-self-start" onClick={() => onChange({ answer, offers: offers.filter((_, i) => i !== n) })}><X size={16} aria-hidden />Remove discount {n + 1}</button>}
          </div>))}
        <p className="text-sm text-soft">Enter only the part you pay, not the app's part. For a flat ₹50 off, enter 100% up to ₹50. Leave the last day empty if it is still running.</p>
        <button type="button" className="link flex items-center gap-1" onClick={() => onChange({ answer, offers: [...offers, NEW_OFFER] })}><Plus size={16} aria-hidden />Add another discount</button>
      </div>}
    </fieldset>
  );
}
