import type { ClaimItem } from "./types";

/** What the platform said about one item, as the owner sees it. */
export type Said = "none" | "full" | "part" | "refused";
export type Answer = { said: Said; part: string; note: string };

export function fromItem(item: ClaimItem): Answer {
  const agreed = item.agreed === null ? null : Number(item.agreed);
  const said = agreed === null ? "none" : agreed === 0 ? "refused" : agreed === Number(item.amount) ? "full" : "part";
  return { said, part: said === "part" ? item.agreed! : "", note: item.reply_note };
}

/** The amount the backend expects: empty for no reply, and 0 for a refusal. */
export function agreed(answer: Answer, item: ClaimItem): string {
  return { none: "", full: item.amount, part: answer.part.trim() || "?", refused: "0" }[answer.said]; // "?" makes the backend ask for an amount
}
