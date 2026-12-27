/** Everything that talks to the Twiggy API: types, fetch, and server-sent events. */
export const API = (import.meta.env.VITE_API_URL || "http://localhost:8000").replace(/\/$/, "");

export type Diet = "veg" | "jain" | "eggetarian" | "nonveg";
export type Dish = {
  id: string; name: string; price: number; veg_type: "veg" | "egg" | "nonveg"; jain_friendly: boolean; spice_level: number;
  allergens: string[]; rating: number; eta_minutes: number; allowed: boolean; blocked_reason: string | null;
};
export type Option = Dish & { restaurant_id: string; restaurant_name: string };
export type Restaurant = {
  id: string; name: string; cuisine: string; rating: number; is_open: boolean; distance_km: number; open_hours: string;
  seller_text_blocked: boolean; dishes: Dish[];
};
export type CartLine = {
  dish_id: string; name: string; quantity: number; unit_price: number; line_total: number; veg_type: Dish["veg_type"]; added_by: string | null;
};
export type Cart = {
  restaurant_id: string | null; restaurant_name: string | null; items: CartLine[]; item_count: number; total: number;
  eta_minutes: number | null; budget: number; over_budget: boolean;
};
export type Preview = { confirmation_id: string; cart: Cart; delivery_address: string; requires_second_confirmation: boolean; warnings: string[] };
export type Order = {
  order_id: string; status: "PLACED" | "ACCEPTED" | "PREPARING" | "OUT_FOR_DELIVERY" | "DELIVERED" | "CANCELLED"; restaurant_name: string;
  items: CartLine[]; total: number; delivery_address: string; eta_minutes: number; placed_at: string; can_cancel: boolean;
  history: { status: string; at: string }[];
};
export type Profile = { diet: Diet; allergens: string[]; city: string; area: string; address: string; budget: number };
export type Me = Profile & { id: string; email: string | null; name: string; unverifiable_allergens: string[] };
export type Meta = { cities: Record<string, string[]>; allergens: string[]; mcp_url: string };

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) { super(message); }
}

export async function api<T>(path: string, options: { method?: string; body?: unknown; token?: string | null } = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(API + path, {
      method: options.method ?? (options.body ? "POST" : "GET"),
      headers: {
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...(options.token ? { Authorization: `Bearer ${options.token}` } : {}),
      },
      body: options.body ? JSON.stringify(options.body) : undefined,
    });
  } catch {
    throw new ApiError(0, "OFFLINE", "Can't reach Twiggy. Check your connection and try again.");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(data.detail) ? data.detail[0]?.msg : undefined;
    throw new ApiError(response.status, data.code ?? "ERROR", data.message ?? detail ?? "Something went wrong. Please try again.");
  }
  return data as T;
}

/** Reads an SSE response. fetch (not EventSource) so the token travels in a header, never in a URL. */
export async function readEvents(response: Response, onEvent: (event: string, data: any) => void): Promise<void> {
  const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop()!;
    for (const block of blocks) {
      const event = /^event: (.+)$/m.exec(block)?.[1];
      const data = /^data: (.+)$/m.exec(block)?.[1];
      if (event && data) onEvent(event, JSON.parse(data));
    }
  }
}

/** Live updates that reconnect by themselves. Returns a function that stops them. */
export function subscribe(path: string, token: string, onEvent: (event: string, data: any) => void): () => void {
  const abort = new AbortController();
  void (async () => {
    let wait = 1000;
    while (!abort.signal.aborted) {
      try {
        const r = await fetch(API + path, { headers: { Authorization: `Bearer ${token}` }, signal: abort.signal });
        if (r.status === 401 || r.status === 403) return;
        if (r.ok) { wait = 1000; await readEvents(r, onEvent); }
      } catch { /* dropped connection: retry below */ }
      await new Promise((resolve) => setTimeout(resolve, wait));
      wait = Math.min(wait * 2, 15000);
    }
  })();
  return () => abort.abort();
}

export const rupees = (n: number) => "₹" + n.toLocaleString("en-IN");
export const label = (s: string) => s.replace(/_/g, " ");
export const DIETS: Record<Diet, string> = { veg: "Vegetarian", jain: "Jain", eggetarian: "Eggetarian", nonveg: "Non-veg" };
