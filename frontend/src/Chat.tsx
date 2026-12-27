import { AnimatePresence, motion } from "motion/react";
import { ArrowUp, Check, ChevronDown, Clock, Mic, RotateCcw, ShieldCheck, Star, X, Volume2, VolumeX } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, label, rupees, type Option, type Order, type Preview } from "./api";
import { Spice, Tracker, VegMark } from "./bits";
import { Orb } from "./Orb";
import type { ChatRules, Message, Step } from "./useGenie";

const TOOL: Record<string, [string, string]> = {
  search_restaurants: ["Searching menus", "Searched menus"], get_menu: ["Reading the menu", "Read the menu"],
  add_to_cart: ["Adding to cart", "Added to cart"], update_cart_item: ["Updating the cart", "Updated the cart"],
  view_cart: ["Checking the cart", "Checked the cart"], preview_order: ["Pricing the cart", "Priced the cart"],
  place_order: ["Placing the order", "Sent the order"], track_order: ["Finding your order", "Found your order"],
  cancel_order: ["Cancelling", "Asked to cancel"], get_order_history: ["Looking at past orders", "Looked at past orders"],
};

function Trace({ steps, busy, latency }: { steps: Step[]; busy?: boolean; latency?: number }) {
  const [open, setOpen] = useState(false);
  if (!steps.length) return null;
  const last = steps[steps.length - 1];
  return (
    <div className="trace">
      <button onClick={() => setOpen(!open)} aria-expanded={open}>
        {busy && last.ok === undefined ? <span className="spinner" /> : <Check size={14} />}
        {busy ? TOOL[last.name]?.[last.ok === undefined ? 0 : 1] : `${steps.length} ${steps.length === 1 ? "step" : "steps"}${latency ? ` in ${(latency / 1000).toFixed(1)} s` : ""}`}
        <ChevronDown size={14} className={open ? "flip" : ""} />
      </button>
      <AnimatePresence>{open && (
        <motion.ol initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }}>
          {steps.map((s) => (
            <li key={s.id} className={s.ok === false ? "bad" : ""}><code>{s.name}</code><span>{s.summary}</span><small>{s.ms !== undefined && `${s.ms} ms`}</small></li>))}
        </motion.ol>)}
      </AnimatePresence>
    </div>
  );
}

export function OptionCards({ options, onPick, disabled }: { options: Option[]; onPick: (o: Option) => void; disabled: boolean }) {
  return (
    <div className="options">{options.map((o, i) => (
      <motion.button key={o.id} className="card option" disabled={disabled} onClick={() => onPick(o)}
        initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: i * 0.05 }}>
        <span className="option-top"><VegMark type={o.veg_type} /><Spice level={o.spice_level} /></span>
        <b>{o.name}</b><small>{o.restaurant_name}</small>
        <span className="facts"><span><Star size={12} />{o.rating}</span><span><Clock size={12} />{o.eta_minutes} min</span></span>
        <span className="option-price">{rupees(o.price)}<i>Add</i></span>
      </motion.button>))}
    </div>
  );
}

export function PreviewCard({ preview, second, active, onYes, onNo, rules }: {
  preview?: Preview; second?: Message["second"]; active: boolean; onYes: (id: string) => void; onNo: () => void; rules?: string;
}) {
  const total = second?.total ?? preview!.cart.total;
  return (
    <motion.div className={`card preview ${second ? "big" : ""}`} initial={{ opacity: 0, scale: 0.97 }} animate={{ opacity: 1, scale: 1 }}>
      {preview && !second && <>
        <header><b>{preview.cart.restaurant_name}</b><span><Clock size={13} />{preview.cart.eta_minutes} min</span></header>
        <ul>{preview.cart.items.map((i) => (
          <li key={i.dish_id + i.added_by}><VegMark type={i.veg_type} /><span>{i.quantity} × {i.name}{i.added_by && <small> for {i.added_by}</small>}</span><span>{rupees(i.line_total)}</span></li>))}
        </ul>
        <p className="muted">To {preview.delivery_address}</p>
        {rules && <p className="checked"><ShieldCheck size={14} />Checked: {rules}</p>}
        {preview.cart.over_budget && <p className="note">Above your usual {rupees(preview.cart.budget)}</p>}
      </>}
      {active ? (
        <footer>
          <button className="ghost" onClick={onNo}>Not yet</button>
          <button className="primary" onClick={() => onYes(second?.confirmation_id ?? preview!.confirmation_id)}>{second ? "Yes, I'm sure" : "Place order"} · {rupees(total)}</button>
        </footer>) : <p className="total"><span>Total</span>{rupees(total)}</p>}
    </motion.div>
  );
}

type Props = {
  messages: Message[]; orders: Record<string, Order>; busy: boolean; rules: ChatRules; token: string; profileRules: string; greeting: string;
  send: (text: string, extra?: { confirmation_id?: string; dish_id?: string; drop_rules?: boolean }) => Promise<unknown>;
  reset: () => void; onVoice: () => void; sound: boolean; onSound: () => void; onError: (e: Error) => void;
};

export function Chat({ messages, orders, busy, rules, token, profileRules, greeting, send, reset, onVoice, sound, onSound, onError }: Props) {
  const [text, setText] = useState("");
  const [ideas, setIdeas] = useState<string[]>([]);
  const [weather, setWeather] = useState("");
  const [dropRules, setDropRules] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  const stated = [rules.diet, ...rules.allergens.map((a) => `no ${label(a)}`)].filter(Boolean).join(", ");

  useEffect(() => {
    api<{ ideas: string[]; weather: { temperature: number; raining: boolean } | null }>("/api/suggestions", { token }).then((s) => {
      setIdeas(s.ideas);
      if (s.weather) setWeather(`${s.weather.temperature}°C${s.weather.raining ? " and raining" : ""}`);
    }).catch(() => {});
  }, [token]);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [messages, busy]);

  const submit = (value: string) => {
    if (!value.trim() || busy) return;
    void send(value.trim(), dropRules ? { drop_rules: true } : {});
    setText(""); setDropRules(false);
  };
  const lastId = messages[messages.length - 1]?.id;

  return (
    <section className="chat" aria-label="Chat with Genie">
      <div className="stream" role="log" aria-live="polite">
        {!messages.length && (
          <motion.div className="welcome" initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }}>
            <button className="orb-button" onClick={onVoice} aria-label="Talk to Genie"><Orb size={190} /></button>
            <h2>{greeting}</h2>
            <p className="muted">{weather ? `It's ${weather} outside. ` : ""}Type below, or tap Genie to talk.</p>
            <div className="ideas">{ideas.map((i) => <button key={i} onClick={() => submit(i)}>{i}</button>)}</div>
          </motion.div>)}
        {messages.map((m) => m.role === "user" ? (
          <motion.div key={m.id} className="bubble" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}>{m.text}</motion.div>
        ) : (
          <motion.article key={m.id} className="genie" initial={{ opacity: 0 }} animate={{ opacity: 1 }}>
            <Orb size={38} state={m.busy ? "thinking" : "off"} />
            <div>
              <Trace steps={m.steps} busy={m.busy} latency={m.stats?.latency_ms} />
              {m.text ? <p>{m.text}</p> : m.busy && !m.steps.length && <p className="typing"><i /><i /><i /></p>}
              {m.options && <OptionCards options={m.options} disabled={busy || m.id !== lastId} onPick={(o) => void send(`Add ${o.name}`, { dish_id: o.id })} />}
              {(m.preview || m.second) && <PreviewCard preview={m.preview} second={m.second} active={!busy && m.id === lastId} rules={profileRules}
                onYes={(id) => void send("Yes, place it", { confirmation_id: id })} onNo={() => void send("No")} />}
              {m.orderId && orders[m.orderId] && <Tracker order={orders[m.orderId]}
                onCancel={() => void api(`/api/orders/${m.orderId}/cancel`, { method: "POST", token }).catch(onError)} />}
            </div>
          </motion.article>))}
        <div ref={end} />
      </div>
      <div className="composer">
        {stated && !dropRules && <p className="stated"><ShieldCheck size={14} />In this chat: {stated}
          <button onClick={() => setDropRules(true)} aria-label="Stop applying these limits"><X size={13} /></button></p>}
        <form onSubmit={(e) => { e.preventDefault(); submit(text); }}>
          {messages.length > 0 && <button type="button" className="icon" onClick={reset} aria-label="New chat" title="New chat"><RotateCcw size={18} /></button>}
          <input value={text} onChange={(e) => setText(e.target.value)} maxLength={1000} placeholder="Something spicy under ₹300…" aria-label="Message Genie" />
          <button type="button" className="icon" onClick={onSound} aria-pressed={sound} aria-label="Read replies aloud" title={sound ? "Mute Genie" : "Read replies aloud"}>{sound ? <Volume2 size={19} /> : <VolumeX size={19} />}</button>
          <button type="button" className="icon" onClick={onVoice} aria-label="Talk to Genie" title="Talk to Genie"><Mic size={19} /></button>
          <button className="icon send" disabled={busy || !text.trim()} aria-label="Send"><ArrowUp size={19} /></button>
        </form>
      </div>
    </section>
  );
}
