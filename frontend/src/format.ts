/** Amounts arrive as text, such as "37398.40". They are only formatted here, never calculated. */
export function rupees(amount: string): string {
  const [whole = "0", paise = ""] = amount.replace("-", "").split(".");
  const grouped = whole.length > 3 ? whole.slice(0, -3).replace(/\B(?=(\d\d)+$)/g, ",") + "," + whole.slice(-3) : whole;
  return `${amount.startsWith("-") ? "-" : ""}₹${grouped}.${paise.padEnd(2, "0").slice(0, 2)}`;
}

export const isZero = (amount: string) => Number(amount) === 0;

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "2026-12-03" as "3 Dec 2026", without the time zone moving it to another day. */
export function day(iso: string): string {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return `${d} ${MONTHS[(m ?? 1) - 1]} ${y}`;
}

/** The backend writes "Rs 35.40" and "2026-12-03" in its explanations. Show them like the rest of the website. */
export const readable = (text: string) => text.replace(/\bRs (?=\d)/g, "₹").replace(/\b20\d\d-[01]\d-[0-3]\d\b/g, day);

export const moment = (iso: string) =>
  new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" });

export const count = (n: number, one: string, many = one + "s") => `${n} ${n === 1 ? one : many}`;

export const messageName = (payout: string) => (payout ? `Payout ${payout}` : "Missing payout reports");
