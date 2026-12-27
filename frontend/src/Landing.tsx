import { AnimatePresence, motion } from "motion/react";
import { ShieldCheck, Mic, Plug } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type Me, type Meta, type Profile } from "./api";
import { Form, Logo, ProfileFields, ThemeToggle } from "./bits";
import { Orb } from "./Orb";

const SCENE = [
  { who: "user", text: "Something spicy under ₹300, here in 30 minutes. No peanuts, I'm vegetarian." },
  { who: "step", text: "Searched the menu. Dishes with peanuts and meat were left out." },
  { who: "genie", text: "Found one that fits. Here is your cart. Shall I place the order?" },
  { who: "user", text: "Make it two." },
  { who: "genie", text: "Two it is, with the new total. Shall I place the order?" },
  { who: "user", text: "Haan, kar do." },
];

function Scene() {
  const [shown, setShown] = useState(1);
  useEffect(() => {
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return setShown(SCENE.length);
    const timer = setInterval(() => setShown((n) => (n >= SCENE.length + 2 ? 1 : n + 1)), 1900);
    return () => clearInterval(timer);
  }, []);
  return (
    <div className="scene" aria-hidden="true">
      <Orb size={132} state={shown % 2 ? "listening" : "speaking"} />
      <div className="scene-lines"><AnimatePresence>
        {SCENE.slice(0, shown).map((line, i) => (
          <motion.p key={i} className={line.who} initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}>{line.text}</motion.p>))}
      </AnimatePresence></div>
    </div>
  );
}

export const EMPTY: Profile = { diet: "veg", allergens: [], city: "Bengaluru", area: "", address: "", budget: 500 };

export function Landing({ meta, waking, onLogin }: { meta: Meta | null; waking: boolean; onLogin: (token: string) => void }) {
  const [mode, setMode] = useState<"try" | "signup" | "login">("try");
  const [profile, setProfile] = useState(EMPTY);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const submit = async () => {
    const r = mode === "try" ? await api<{ token: string }>("/api/eval/token", { body: profile })
      : mode === "signup" ? await api<{ token: string; user: Me }>("/api/auth/signup", { body: { ...profile, email, password, name } })
      : await api<{ token: string; user: Me }>("/api/auth/login", { body: { email, password } });
    onLogin(r.token);
  };
  return (
    <div className="landing">
      <section className="pitch">
        <div className="top"><Logo /><ThemeToggle /></div>
        <h1>Say what you feel like. Genie orders it right.</h1>
        <p className="lead">Dinner that fits your diet, your allergies, your budget and your clock. Nothing is ordered until you say yes.</p>
        <Scene />
        <ul className="points">
          <li><ShieldCheck size={18} />Allergens are blocked in code, every time</li>
          <li><Mic size={18} />Talk in English, Hindi or Hinglish</li>
          <li><Plug size={18} />Works inside Claude, Cursor and any MCP app</li>
        </ul>
      </section>
      <section className="gate">
        <div className="tabs" role="tablist">
          {([["try", "Try it now"], ["signup", "Sign up"], ["login", "Log in"]] as const).map(([key, text]) => (
            <button key={key} role="tab" aria-selected={mode === key} onClick={() => setMode(key)}>{text}
              {mode === key && <motion.span layoutId="tab" className="tab-line" />}</button>))}
        </div>
        {!meta ? <p className="waking"><span className="spinner" />{waking ? "Waking the kitchen. The first visit can take up to a minute." : "Loading…"}</p> : (
          <Form key={mode} submit={submit} action={mode === "try" ? "Start ordering" : mode === "signup" ? "Create account" : "Log in"}>
            {mode === "try" && <p className="muted">No account needed. Tell Genie how you eat and start talking.</p>}
            {mode === "signup" && <label>Name<input value={name} maxLength={60} autoComplete="name" onChange={(e) => setName(e.target.value)} /></label>}
            {mode !== "try" && <>
              <label>Email<input type="email" required value={email} autoComplete="email" onChange={(e) => setEmail(e.target.value)} /></label>
              <label>Password<input type="password" required minLength={mode === "signup" ? 8 : 1} value={password}
                autoComplete={mode === "signup" ? "new-password" : "current-password"} onChange={(e) => setPassword(e.target.value)} />
                {mode === "signup" && <small>At least 8 characters</small>}</label></>}
            {mode !== "login" && <ProfileFields meta={meta} value={profile} onChange={setProfile} />}
          </Form>)}
      </section>
    </div>
  );
}
