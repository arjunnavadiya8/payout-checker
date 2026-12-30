import { House, ListChecks, LogOut, MessageSquareText, Upload as UploadIcon } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, ScrollRestoration, useLocation, useNavigate } from "react-router";
import { get, post, Refusal } from "./api";
import type { Me } from "./types";
import { Button, Loading, MeContext, Notices, Page, Problem } from "./ui";

const LINKS = [
  { to: "/", label: "Overview", Icon: House }, { to: "/cases", label: "Cases", Icon: ListChecks },
  { to: "/messages", label: "Messages", Icon: MessageSquareText }, { to: "/upload", label: "Upload", Icon: UploadIcon },
];

export function App() {
  const [me, setMe] = useState<Me>();
  const [error, setError] = useState<Refusal>();
  const { pathname, search, state } = useLocation();
  const next = useRef("");
  const navigate = useNavigate();
  const refresh = useCallback(async (goTo = "") => {
    try {
      next.current = goTo;
      setMe(await get<Me>("/me"));
      setError(undefined);
    } catch (e) {
      setError(e as Refusal);
    }
  }, []);
  useEffect(() => void refresh(), [refresh]);
  useEffect(() => {
    const again = () => void refresh();
    window.addEventListener("logged-out", again);
    return () => window.removeEventListener("logged-out", again);
  }, [refresh]);

  const atLogin = pathname === "/login";
  useEffect(() => {
    if (me && !me.user && !atLogin) navigate("/login", { replace: true, state: { from: pathname + search } });
    if (me?.user && atLogin) navigate(next.current || state?.from || "/", { replace: true }); // back to the page they asked for
  }, [me, atLogin, navigate, pathname, search, state]);

  if (error && !me) return <main className="mx-auto max-w-3xl p-6"><Problem error={error} reload={() => void refresh()} /></main>;
  if (!me || !me.user !== atLogin) return <main className="mx-auto max-w-3xl p-6"><Loading /></main>;
  return (
    <MeContext value={{ me, refresh }}>
      <Notices>
        <ScrollRestoration />
        {me.user ? <Frame key={me.user.email} me={me} /> : <Outlet />}
      </Notices>
    </MeContext>
  );
}

function Frame({ me }: { me: Me }) {
  async function logOut() {
    await post("/logout").catch(() => {});
    window.location.assign("/login"); // a full reload, so nothing stays in the page's memory
  }
  return (
    <div className="md:grid md:min-h-screen md:grid-cols-[15rem_1fr]">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:z-40 focus:bg-white focus:p-3">Skip to content</a>
      <header className="flex items-center gap-3 border-b border-line bg-white px-4 py-3 md:sticky md:top-0 md:h-screen md:flex-col md:items-stretch md:gap-6 md:border-r md:border-b-0 md:p-5">
        <Link to="/" className="flex min-w-0 flex-1 items-center gap-3 md:flex-none">
          <img src="/icon.svg" alt="" className="size-9" />
          <span className="min-w-0"><span className="block truncate font-semibold leading-tight">{me.user!.cafe_name}</span><span className="block text-sm text-soft">Payout checker</span></span>
        </Link>
        <nav aria-label="Main" className="fixed inset-x-0 bottom-0 z-20 grid grid-cols-4 border-t border-line bg-white md:static md:flex md:flex-1 md:flex-col md:gap-1 md:border-0">
          {LINKS.map(({ to, label, Icon }) => (
            <NavLink key={to} to={to} end={to === "/"} className={({ isActive }) =>
              `flex flex-col items-center gap-0.5 py-2 text-sm font-medium md:flex-row md:gap-3 md:rounded-xl md:px-3 md:py-2.5 md:text-base ${isActive ? "text-brand md:bg-mint" : "text-soft hover:text-ink md:hover:bg-page"}`}>
              <Icon size={20} aria-hidden />{label}
            </NavLink>
          ))}
        </nav>
        <button onClick={logOut} className="flex items-center gap-2 rounded-xl p-2 text-soft hover:text-ink md:px-3"><LogOut size={20} aria-hidden />{me.is_demo ? "End demo" : "Log out"}</button>
      </header>
      <main id="main" className="min-w-0 px-4 pt-6 pb-28 md:px-10 md:pt-8 md:pb-16">
        <div className="mx-auto max-w-5xl">
          {me.is_demo && <p className="mb-6 text-sm text-soft">
            {me.user!.sample ? "Demo with made-up data. Do not enter personal details." : "Demo copy with your own files. Do not upload personal details."} End demo deletes this copy. Otherwise it closes after 12 hours and is deleted at the next visit.{" "}
            <a className="link" href="https://github.com/arjunnavadiya8/payout-checker">See the code</a>
          </p>}
          <Outlet />
        </div>
      </main>
    </div>
  );
}

export const NotFound = () => <Page title="Nothing here" intro="This page does not exist."><Link to="/" className="btn">Go to the overview</Link></Page>;

export const Crash = () => (
  <main className="mx-auto max-w-3xl p-6">
    <h1>Something went wrong</h1><p className="my-4">The page stopped working. Nothing you already saved is lost.</p>
    <Button onClick={() => window.location.assign("/")}>Reload</Button>
  </main>
);
