/** Small shared pieces. */
import { motion } from "motion/react";
import { Minus, Moon, Plus, Sun } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { DIETS, label, rupees, type Diet, type Dish, type Meta, type Order, type Profile } from "./api";

export const Logo = () => (
  <span className="logo"><img src="/favicon.svg" alt="" width="30" height="30" />Twiggy <em>Genie</em></span>
);

/** Follows the device until the person picks a side; index.html applies the saved choice before first paint. */
export function ThemeToggle() {
  const [theme, setTheme] = useState(document.documentElement.dataset.theme ?? "light");
  const apply = (next: string) => { document.documentElement.dataset.theme = next; setTheme(next); };
  useEffect(() => {
    const device = matchMedia("(prefers-color-scheme: dark)");
    const follow = () => { if (!localStorage.getItem("twiggy-theme")) apply(device.matches ? "dark" : "light"); };
    device.addEventListener("change", follow);
    return () => device.removeEventListener("change", follow);
  }, []);
  const next = theme === "dark" ? "light" : "dark";
  const pick = () => { localStorage.setItem("twiggy-theme", next); apply(next); };
  return <button className="icon" onClick={pick} aria-label={`Switch to ${next} mode`} title={`Switch to ${next} mode`}>{theme === "dark" ? <Sun size={19} /> : <Moon size={19} />}</button>;
}

/** The square-and-dot mark every Indian menu uses. */
export function VegMark({ type }: { type: Dish["veg_type"] }) {
  const name = { veg: "Vegetarian", egg: "Contains egg", nonveg: "Non-vegetarian" }[type];
  return <span className={`vegmark ${type}`} role="img" aria-label={name} title={name} />;
}

export function Spice({ level }: { level: number }) {
  return (
    <span className="spice" role="img" aria-label={`Spice ${level} of 5`} title={`Spice ${level} of 5`}>
      {[1, 2, 3, 4, 5].map((n) => <i key={n} className={n <= level ? "on" : ""} />)}
    </span>
  );
}

export function Stepper({ quantity, onChange, name }: { quantity: number; onChange: (n: number) => void; name: string }) {
  return (
    <span className="stepper">
      <button onClick={() => onChange(quantity - 1)} aria-label={`One less ${name}`}><Minus size={14} /></button>
      <motion.b key={quantity} initial={{ y: -8, opacity: 0 }} animate={{ y: 0, opacity: 1 }}>{quantity}</motion.b>
      <button onClick={() => onChange(quantity + 1)} aria-label={`One more ${name}`}><Plus size={14} /></button>
    </span>
  );
}

const STAGES = [["PLACED", "Placed"], ["ACCEPTED", "Accepted"], ["PREPARING", "Cooking"], ["OUT_FOR_DELIVERY", "On the way"], ["DELIVERED", "Delivered"]];

export function Tracker({ order, onCancel }: { order: Order; onCancel?: () => void }) {
  const at = STAGES.findIndex(([s]) => s === order.status);
  const cancelled = order.status === "CANCELLED";
  return (
    <div className="card tracker">
      <header>
        <div><b>{order.restaurant_name}</b><small>{order.order_id} · {rupees(order.total)}</small></div>
        <span className={`status ${order.status.toLowerCase()}`} aria-live="polite">{cancelled ? "Cancelled" : STAGES[at][1]}</span>
      </header>
      {!cancelled && (
        <div className="track">
          <div className="rail"><motion.div animate={{ width: `${(at / 4) * 100}%` }} transition={{ type: "spring", stiffness: 60, damping: 18 }} /></div>
          <ol>{STAGES.map(([s, text], i) => <li key={s} className={i < at ? "done" : i === at ? "now" : ""}>{text}</li>)}</ol>
        </div>
      )}
      <p className="muted">{order.items.map((i) => `${i.quantity} × ${i.name}`).join(", ")}</p>
      {order.can_cancel && onCancel && <button className="link danger" onClick={onCancel}>Cancel order</button>}
    </div>
  );
}

export function ProfileFields({ meta, value, onChange }: { meta: Meta; value: Profile; onChange: (p: Profile) => void }) {
  const set = (change: Partial<Profile>) => onChange({ ...value, ...change });
  const [other, setOther] = useState("");
  const extra = value.allergens.filter((a) => !meta.allergens.includes(a));
  const toggle = (a: string) => set({ allergens: value.allergens.includes(a) ? value.allergens.filter((x) => x !== a) : [...value.allergens, a] });
  const addOther = () => { if (other.trim() && !value.allergens.includes(other.trim())) toggle(other.trim()); setOther(""); };
  return (
    <>
      <fieldset><legend>I eat</legend>
        <div className="chips">{(Object.keys(DIETS) as Diet[]).map((d) => (
          <button type="button" key={d} className="chip" aria-pressed={value.diet === d} onClick={() => set({ diet: d })}>{DIETS[d]}</button>))}
        </div>
      </fieldset>
      <fieldset><legend>I'm allergic to</legend>
        <div className="chips">{[...meta.allergens, ...extra].map((a) => (
          <button type="button" key={a} className="chip warn" aria-pressed={value.allergens.includes(a)} onClick={() => toggle(a)}>{label(a)}</button>))}
          <input className="chip-input" value={other} placeholder="Other" aria-label="Other allergy" maxLength={40} onChange={(e) => setOther(e.target.value)}
            onBlur={addOther} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addOther(); } }} />
        </div>
        {extra.length > 0 && <p className="note">Twiggy's menus don't list {extra.join(", ")}, so Genie can't check for it. Please ask the restaurant.</p>}
      </fieldset>
      <div className="row">
        <label>City<select value={value.city} onChange={(e) => set({ city: e.target.value, area: meta.cities[e.target.value][0] })}>
          {Object.keys(meta.cities).map((c) => <option key={c}>{c}</option>)}</select></label>
        <label>Area<select value={value.area || meta.cities[value.city][0]} onChange={(e) => set({ area: e.target.value })}>
          {meta.cities[value.city].map((a) => <option key={a}>{a}</option>)}</select></label>
      </div>
      <div className="row">
        <label className="grow">Flat, street<input value={value.address} maxLength={200} autoComplete="street-address" placeholder="12, 4th Cross" onChange={(e) => set({ address: e.target.value })} /></label>
        <label>Usual budget (₹)<input type="number" min={0} max={100000} step={50} value={value.budget} onChange={(e) => set({ budget: Number(e.target.value) })} /></label>
      </div>
    </>
  );
}

/** A form that shows its own progress and error. */
export function Form({ children, action, submit }: { children: React.ReactNode; action: string; submit: () => Promise<void> }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true); setError("");
    try { await submit(); } catch (x) { setError((x as Error).message); }
    setBusy(false);
  };
  return (
    <form onSubmit={onSubmit}>
      {children}
      {error && <p className="error" role="alert">{error}</p>}
      <button className="primary wide" disabled={busy}>{busy ? "One moment…" : action}</button>
    </form>
  );
}
