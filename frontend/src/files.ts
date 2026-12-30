import type { SavedOffer, Terms } from "./types";

export type FileName = "pos_orders" | "payout_report" | "bank_statement" | "owner_records" | "contract_terms";

/** Guess which file this is from its name, so all of them can be dropped at once. */
export function guess(name: string): FileName | undefined {
  const n = name.toLowerCase();
  if (n.endsWith(".json")) return "contract_terms";
  if (!/\.(csv|xlsx?)$/.test(n)) return undefined; // the server explains why it cannot read an old .xls
  if (/payout|settle/.test(n)) return "payout_report";
  if (/bank|statement/.test(n)) return "bank_statement";
  if (/record|note|owner|complaint/.test(n)) return "owner_records";
  if (/pos|order|sale|bill/.test(n)) return "pos_orders";
}

/** What the owner types about the contract. Rates are in percent, as contracts write them. */
export const CONTRACT = [
  { key: "commission_rate", label: "Commission", unit: "%", start: "" },
  { key: "collection_fee_rate", label: "Payment collection fee", unit: "%", start: "" },
  { key: "gst_on_fees_rate", label: "GST on fees", unit: "%", start: "18" },
  { key: "tds_rate", label: "TDS", unit: "%", start: "0.1" },
  { key: "payout_days_after_cycle_end", label: "Payout comes after the week ends", unit: "days", start: "4" },
  { key: "dispute_window_days_from_payout", label: "Time to raise a claim", unit: "days", start: "30" },
] as const;
export type Contract = Record<string, string>;

/** Move the decimal point as text: 0.1 / 100 in JavaScript is 0.001, but 0.07 / 100 is 0.0007000000000000001. */
export function shift(value: string, places: number): string {
  const [whole = "", part = ""] = value.trim().split(".");
  const digits = whole + part, point = whole.length + places;
  const all = point <= 0 ? "0".repeat(1 - point) + digits : digits.padEnd(point, "0");
  const at = point <= 0 ? 1 : point;
  const text = `${all.slice(0, at).replace(/^0+(?=\d)/, "")}.${all.slice(at)}`;
  return text.replace(/\.?0*$/, "") || "0";
}

const isRate = (key: string) => key.endsWith("_rate");

export function fromTerms(terms: Terms | null): Contract {
  const contract: Contract = { platform: String(terms?.platform ?? ""), cafe_name: String(terms?.cafe_name ?? ""),
    restaurant_id: String(terms?.restaurant_id ?? ""), cycle_start_weekday: String(terms?.cycle_start_weekday ?? "Sunday") };
  for (const { key, start } of CONTRACT) {
    const old = terms?.[key];
    contract[key] = old === undefined ? start : isRate(key) ? shift(String(old), 2) : String(old);
  }
  return contract;
}

/** Discounts the owner agreed to pay for. "skip" leaves them unchecked, so nothing is claimed by guesswork. */
export type Offer = { percent: string; max: string; from: string; to: string };
export type Discounts = { answer: "skip" | "none" | "some"; offers: Offer[] };
export const NEW_OFFER: Offer = { percent: "", max: "", from: "", to: "" };

export function fromOffers(terms: Terms | null): Discounts {
  const saved = terms?.discount_offers;
  if (!saved) return { answer: "skip", offers: [] };
  const offers = saved.map((o) => ({ percent: shift(o.rate, 2), max: o.max_amount ?? "", from: o.from, to: o.to ?? "" }));
  return { answer: offers.length ? "some" : "none", offers };
}

function toOffers({ answer, offers }: Discounts): SavedOffer[] | undefined {
  if (answer === "skip") return undefined;
  return answer === "none" ? [] : offers.map((o) => ({ rate: shift(o.percent, -2), from: o.from, ...(o.to && { to: o.to }), ...(o.max && { max_amount: o.max }) }));
}

/** The file the checker reads. Settings that are not on the form keep their last value. */
export function toTerms(contract: Contract, asOf: string, old: Terms | null, discounts: Discounts): Terms {
  const terms: Terms = { fee_and_tds_base: "gross_amount minus restaurant_discount", bank_credit_grace_days: 1, rounding_tolerance_inr: "1.00",
    ...old, as_of_date: asOf, cycle_start_weekday: contract.cycle_start_weekday!, platform: contract.platform!.trim(), cafe_name: contract.cafe_name!.trim(),
    restaurant_id: contract.restaurant_id!.trim(), discount_offers: toOffers(discounts) };
  for (const { key } of CONTRACT) terms[key] = isRate(key) ? shift(contract[key]!, -2) : Number(contract[key]);
  return terms;
}
