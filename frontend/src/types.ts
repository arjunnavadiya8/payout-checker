export type Me = { is_demo: boolean; ai_name: string; user: { email: string; cafe_name: string; today: string; sample: boolean } | null };

export type Choice = "CLAIM" | "EXPLAIN" | "DROP";
export type Event = { action: string; at: string; email: string };

export type Case = {
  id: number; case_type: string; title: string; status: string; decision: string; explanation: string;
  payout_id: string; order_id: string; line_id: string; week: string | null; deadline: string | null;
  amount: string; approved_amount: string | null; note: string; ai_decision: string | null; quote: string | null;
  english: string | null; suspicious: boolean | null; choice: Choice | null; choices: Choice[];
  approval_id: number | null; cleared_at: string | null; history?: Event[];
};
export type CaseGroup = { name: string; label: string; cases: Case[] };

export type MessageRow = { payout_id: string; items: number; total: string; edited: boolean; stale: boolean };
export type Message = MessageRow & { basis: string; text: string; draft: string; checks: string[]; warnings: string[]; cases: Case[] };

export type ClaimState = "send" | "reply" | "money" | "done";
type ClaimBase = {
  id: number; payout_id: string; state: ClaimState; due: string | null; claimed: string; agreed: string;
  recovered: string; owed: string; unanswered: number;
};
export type ClaimRow = ClaimBase & { items: number };
export type ClaimItem = {
  case_id: number; title: string; order_id: string; line_id: string; amount: string; agreed: string | null; reply_note: string;
  checks: { id: number; status: CheckStatus; decision: string | null }[];
};
export type Claim = ClaimBase & {
  text: string; email: string; approved_at: string; sent_on: string | null; ticket: string; items: ClaimItem[];
  receipts: { id: number; amount: string; received_on: string; reference: string }[]; can_undo_sent: boolean; history: Event[];
};

export type Overview = {
  found: string; totals: { approved: string; sent: string; agreed: string; recovered: string }; unread: number; answer: number;
  messages: MessageRow[]; to_send: ClaimRow[]; to_chase: ClaimRow[]; waiting: ClaimRow[];
  uploads: { id: number; created_at: string; as_of: string; orders: number; payout_lines: number }[];
};

export type NewCheck = { title: string; order_id: string; line_id: string; amount: string; reply: string; is_sample: boolean };
export type CheckStatus = "RUNNING" | "QUESTION" | "READY" | "DECIDED";
export type Check = {
  id: number; approval_id: number; case_id: number; status: CheckStatus; decision: "ACCEPT" | "CHALLENGE" | null;
  question: string; problem: string; reply: string; amount: string | null; ai_decision: string | null;
  result: { suggestion?: "ACCEPT" | "CHALLENGE" | "UNSURE"; reason?: string; evidence?: string[] };
  evidence: { id: string; fact: string; private?: boolean }[]; steps: string[]; message: string;
};

export type SavedOffer = { rate: string; from: string; to?: string; max_amount?: string };
export type Terms = Record<string, string | number | SavedOffer[] | undefined> & { discount_offers?: SavedOffer[] };
export type UploadInfo = { terms: Terms | null; max_bytes: number | null; uploads_allowed: number | null };
