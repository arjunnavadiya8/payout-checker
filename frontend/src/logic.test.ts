import { expect, test } from "vitest";
import { CONTRACT, fromOffers, fromTerms, guess, shift, toTerms } from "./files";
import { day, rupees, readable } from "./format";
import { agreed, fromItem } from "./reply";
import type { ClaimItem } from "./types";

test("amounts keep every paisa and use Indian commas", () => {
  expect(["0.00", "5", "999.9", "1000.00", "37398.40", "100000.05", "12345678.90", "-1500.00"].map(rupees)).toEqual(
    ["₹0.00", "₹5.00", "₹999.90", "₹1,000.00", "₹37,398.40", "₹1,00,000.05", "₹1,23,45,678.90", "-₹1,500.00"]);
  expect(readable("Pay Rs 35.40, not Mrs 5, by 2026-12-03")).toBe("Pay ₹35.40, not Mrs 5, by 3 Dec 2026");
  expect(day("2026-12-03")).toBe("3 Dec 2026");
});

test("files are recognised by name", () => {
  expect(["pos_orders.csv", "Payout_Report_Orders.csv", "HDFC statement.CSV", "my notes.csv", "terms.json", "menu.pdf", "x.csv", "Zomato Settlement.xlsx", "Bank.xls"].map(guess))
    .toEqual(["pos_orders", "payout_report", "bank_statement", "owner_records", "contract_terms", undefined, undefined, "payout_report", "bank_statement"]);
});

test("percentages become exact rates and back", () => {
  for (const [percent, rate] of [["22", "0.22"], ["0.1", "0.001"], ["0.07", "0.0007"], ["2", "0.02"], ["18.5", "0.185"], ["0", "0"], ["99.9999", "0.999999"]] as const) {
    expect(shift(percent, -2)).toBe(rate);
    expect(shift(rate, 2)).toBe(percent);
  }
  expect(shift("22.0", -2)).toBe("0.22");
});

test("the contract form gives back the same contract", () => {
  const old = { platform: "FoodApp", cafe_name: "A", restaurant_id: "1", as_of_date: "2026-12-03", commission_rate: "0.22", collection_fee_rate: "0.02",
    gst_on_fees_rate: "0.18", tds_rate: "0.001", fee_and_tds_base: "gross_amount minus restaurant_discount", cycle_start_weekday: "Sunday",
    payout_days_after_cycle_end: 4, bank_credit_grace_days: 2, dispute_window_days_from_payout: 30, rounding_tolerance_inr: "1.00" };
  expect(toTerms(fromTerms(old), "2026-12-03", old, fromOffers(old))).toEqual(old);
  for (const discount_offers of [[], [{ rate: "0.1", from: "2026-11-01", to: "2026-11-21" }, { rate: "1", from: "2026-11-05", max_amount: "50" }]]) {
    const terms = { ...old, discount_offers };
    expect(toTerms(fromTerms(terms), "2026-12-03", terms, fromOffers(terms))).toEqual(terms);
  }
  const forgotten = toTerms(fromTerms(old), "2026-12-03", { ...old, discount_offers: [] }, { answer: "skip", offers: [] });
  expect(JSON.parse(JSON.stringify(forgotten))).not.toHaveProperty("discount_offers");
  expect(CONTRACT.every(({ key }) => key in old)).toBe(true);
});

test("a reply is saved as the backend expects", () => {
  const item = (value: string | null) => ({ amount: "184.00", agreed: value, reply_note: "" }) as ClaimItem;
  expect([null, "0.00", "184.00", "50.00"].map((v) => fromItem(item(v)).said)).toEqual(["none", "refused", "full", "part"]);
  expect([null, "0.00", "184.00", "50.00"].map((v) => agreed(fromItem(item(v)), item(v)))).toEqual(["", "0", "184.00", "50.00"]);
  expect(agreed({ said: "part", part: " ", note: "" }, item(null))).toBe("?");
});
