import { FileSearch, Send, ShieldCheck } from "lucide-react";
import { useContext, useState } from "react";
import { type Done, post } from "../api";
import { Box, Button, MeContext, Page, useAction, useMe } from "../ui";

export const Welcome = () => (useMe().is_demo ? <DemoWelcome /> : <Login />);

function useEnter() {
  const { refresh } = useContext(MeContext);
  return async (path: string, data?: Record<string, string | boolean>) => {
    const done = await post<Done>(path, data);
    await refresh(done.go === "/" ? "" : done.go);
  };
}

function Login() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const { busy, error, run } = useAction();
  const enter = useEnter();
  return (
    <main className="mx-auto max-w-md px-4 py-16">
      <div className="card">
        <img src="/icon.svg" alt="" className="mb-4 size-12" />
        <Page title="Payout checker">
          <form className="space-y-5" onSubmit={(e) => { e.preventDefault(); void run("login", () => enter("/login", { email, password })); }}>
            {error && <Box kind="bad">{error}</Box>}
            <label className="label">Email<input className="field" type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} /></label>
            <label className="label">Password<input className="field" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></label>
            <Button type="submit" className="w-full" busy={!!busy}>Log in</Button>
          </form>
        </Page>
      </div>
    </main>
  );
}

const STEPS = [
  { Icon: FileSearch, title: "It compares your records", text: "Your sales, contract and bank statement against the app's payout report." },
  { Icon: Send, title: "It writes the claim", text: "You check it, change it if you like, and send it yourself." },
  { Icon: ShieldCheck, title: "It checks refusals", text: "If the app says no, AI looks for proof in your own records." },
];

function DemoWelcome() {
  const { busy, error, run } = useAction();
  const enter = useEnter();
  return (
    <main className="mx-auto max-w-6xl px-4 py-8 sm:px-8 sm:py-14">
      <div className="mb-10 flex items-center gap-3 font-semibold"><img src="/icon.svg" alt="" className="size-9" />Payout checker</div>
      <div className="grid items-center gap-10 lg:grid-cols-[1.15fr_1fr]">
        <div>
          <Page title="Find the money a delivery app kept from your cafe">
            <p className="max-w-xl text-lg text-soft">See which orders were not paid, which fees were too high and what is missing from your bank. Then claim it back.</p>
            {error && <Box kind="bad">{error}</Box>}
            <div className="flex flex-wrap gap-3">
              <Button busy={busy === "sample"} onClick={() => run("sample", () => enter("/demo"))}>Try it with sample data</Button>
              <Button className="btn-plain" busy={busy === "own"} onClick={() => run("own", () => enter("/demo", { own_files: true }))}>Upload my own files</Button>
            </div>
            <p className="text-sm text-soft">No sign-up. The sample is a made-up month with 500 orders.</p>
          </Page>
        </div>
        <Example />
      </div>
      <ul className="mt-14 grid gap-6 border-t border-line pt-8 sm:grid-cols-3">
        {STEPS.map(({ Icon, title, text }) => <li key={title}><Icon className="text-brand" aria-hidden /><h2 className="mt-2">{title}</h2><p className="text-soft">{text}</p></li>)}
      </ul>
      <p className="mt-10 text-sm text-soft">Not connected to any delivery app. <a className="link" href="https://github.com/arjunnavadiya8/payout-checker">See the code and how it was tested</a></p>
    </main>
  );
}

/** One real finding from the sample month. */
const Example = () => (
  <figure className="card shadow-xl shadow-brand/10 sm:p-8">
    <figcaption className="mb-5 font-semibold">One finding from the sample month</figcaption>
    <dl className="space-y-4 text-lg">
      <div className="flex justify-between gap-4"><dt className="text-soft">Payout report says</dt><dd className="money">₹37,398.40</dd></div>
      <div className="flex justify-between gap-4"><dt className="text-soft">Your bank received</dt><dd className="money">₹36,398.40</dd></div>
      <div className="flex items-end justify-between gap-4 border-t-2 border-dashed border-line pt-4"><dt className="font-semibold">Missing</dt><dd className="money text-4xl text-brand">₹1,000.00</dd></div>
    </dl>
  </figure>
);
