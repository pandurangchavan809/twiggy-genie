/** Chat state: sends messages, applies the event stream, and mirrors the live cart and orders. */
import { useCallback, useEffect, useRef, useState } from "react";
import { api, API, type Cart, type Option, type Order, type Preview, readEvents, subscribe } from "./api";

export type Step = { id: number; name: string; ok?: boolean; ms?: number; summary?: string };
export type Message = {
  id: number; role: "user" | "genie"; text: string; steps: Step[]; busy?: boolean; options?: Option[]; preview?: Preview;
  second?: { confirmation_id: string; total: number }; orderId?: string; stats?: { latency_ms: number; model: string; fallback: boolean };
};
export type ChatRules = { diet: string | null; allergens: string[] };
export type Extra = { confirmation_id?: string; dish_id?: string; drop_rules?: boolean };

let nextId = 1;

export function useGenie(token: string, onExpired: () => void) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [cart, setCart] = useState<Cart | null>(null);
  const [orders, setOrders] = useState<Record<string, Order>>({});
  const [rules, setRules] = useState<ChatRules>({ diet: null, allergens: [] });
  const [busy, setBusy] = useState(false);
  const conversation = useRef<string | null>(null);
  const sending = useRef(false);

  useEffect(() => {
    const refresh = () => {
      api<Cart>("/api/cart", { token }).then(setCart).catch((e) => e.status === 401 && onExpired());
      api<{ orders: Order[] }>("/api/orders", { token })
        .then((h) => setOrders(Object.fromEntries(h.orders.map((o) => [o.order_id, o])))).catch(() => {});
    };
    // "ready" fires on every (re)connect, so anything missed while offline is fetched again.
    return subscribe("/api/events", token, (event, data) => {
      if (event === "ready") refresh();
      if (event === "cart") setCart(data);
      if (event === "order") setOrders((all) => ({ ...all, [data.order_id]: data }));
    });
  }, [token, onExpired]);

  /** Resolves to Genie's final reply, so voice mode can speak it. */
  const send = useCallback(async (text: string, extra: Extra = {}): Promise<{ text: string; language: string }> => {
    if (sending.current) return { text: "", language: "en" };
    sending.current = true;
    setBusy(true);
    const id = nextId++;
    let reply = "";
    let language = "en";
    setMessages((all) => [...all, { id: nextId++, role: "user", text, steps: [] }, { id, role: "genie", text: "", steps: [], busy: true }]);
    const patch = (change: (m: Message) => Partial<Message>) =>
      setMessages((all) => all.map((m) => (m.id === id ? { ...m, ...change(m) } : m)));
    try {
      const response = await fetch(`${API}/api/genie/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({ message: text, conversation_id: conversation.current, ...extra }),
      });
      if (response.status === 401) onExpired();
      if (!response.ok) throw new Error((await response.json()).message);
      await readEvents(response, (event, data) => {
        if (event === "start") { conversation.current = data.conversation_id; language = data.language; setRules(data.chat_rules); }
        else if (event === "delta") { reply += data.text; patch(() => ({ text: reply })); }
        else if (event === "discard") { reply = ""; patch(() => ({ text: "" })); }
        else if (event === "tool_start") patch((m) => ({ steps: [...m.steps, { id: data.id, name: data.name }] }));
        else if (event === "tool_end") patch((m) => ({ steps: m.steps.map((s) => (s.id === data.id ? { ...s, ...data } : s)) }));
        else if (event === "options") patch(() => ({ options: data.dishes }));
        else if (event === "preview") patch(() => ({ preview: data }));
        else if (event === "second_confirmation") patch(() => ({ second: data }));
        else if (event === "cart") setCart(data);
        else if (event === "order") { setOrders((all) => ({ ...all, [data.order_id]: data })); patch(() => ({ orderId: data.order_id })); }
        else if (event === "done") patch(() => ({ stats: data }));
        else if (event === "error") throw new Error(data.message);
      });
    } catch (error) {
      reply = error instanceof Error && error.message !== "Failed to fetch" ? error.message : "I lost the connection. Nothing was ordered. Please try again.";
      patch(() => ({ text: reply }));
    } finally {
      patch(() => ({ busy: false }));
      sending.current = false;
      setBusy(false);
    }
    return { text: reply, language };
  }, [token, onExpired]);

  const reset = useCallback(() => { conversation.current = null; setMessages([]); setRules({ diet: null, allergens: [] }); }, []);
  return { messages, cart, setCart, orders, rules, busy, send, reset };
}
