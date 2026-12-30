import { useCallback, useEffect, useRef, useState } from "react";

/** What the backend said when it refused something. `body` can hold more than the message. */
export class Refusal extends Error {
  constructor(public status: number, message: string, public body: Record<string, unknown> = {}) {
    super(message);
  }
}

export type Done = { go: string; notice: string; payout?: string };
type Value = string | number | boolean | Blob | (string | number)[] | undefined;

async function request(path: string, init?: RequestInit) {
  let response: Response;
  try {
    response = await fetch("/app" + path, init);
  } catch {
    throw new Refusal(0, "Could not reach the server. Check your internet connection and try again.");
  }
  const body = await response.json().catch(() => ({}));
  if (response.ok) return body;
  if (response.status === 401) window.dispatchEvent(new Event("logged-out"));
  throw new Refusal(response.status, body.error ?? "Something went wrong on the server. Please try again.", body);
}

export function post<T = Done>(path: string, data: Record<string, Value> = {}): Promise<T> {
  const form = new FormData();
  for (const [name, value] of Object.entries(data)) {
    if (value === undefined) continue;
    for (const v of Array.isArray(value) ? value : [value]) form.append(name, v instanceof Blob ? v : String(v));
  }
  return request(path, { method: "POST", body: form });
}

export const get = <T>(path: string): Promise<T> => request(path);

/** Load what a screen shows. It is never cached: old amounts would be worse than a short wait. */
export function useData<T>(path: string) {
  const [state, setState] = useState<{ path: string; data?: T; error?: Refusal }>({ path });
  const latest = useRef(0);
  const reload = useCallback(async () => {
    const mine = ++latest.current;
    try {
      const data = await get<T>(path);
      if (mine === latest.current) setState({ path, data });
    } catch (error) {
      if (mine === latest.current) setState({ path, error: error as Refusal });
    }
  }, [path]);
  useEffect(() => {
    void reload();
    return () => void latest.current++;
  }, [reload]);
  const current = state.path === path ? state : { path }; // never show the previous screen's data under a new address
  return { data: current.data, error: current.error, reload };
}
