import "@fontsource-variable/bricolage-grotesque";
import "@fontsource-variable/figtree";
import "./styles.css";
import { AnimatePresence, motion, MotionConfig } from "motion/react";
import { MessageCircle, Plug, ReceiptText, ShoppingBag, Store, UserRound, X } from "lucide-react";
import { StrictMode, useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { api, DIETS, label, rupees, type Me, type Meta } from "./api";
import { Logo, ThemeToggle } from "./bits";
import { Cart } from "./Cart";
import { Chat } from "./Chat";
import { Landing } from "./Landing";
import { Browse, Connect, Group, Orders, ProfilePage } from "./Pages";
import { speak } from "./speech";
import { useGenie, type Extra } from "./useGenie";
import { useVoice } from "./useVoice";
import { VoiceRoom } from "./VoiceRoom";

const KEY = "twiggy-token";
const SOUND = "twiggy-sound";
const VIEWS = [["chat", "Genie", MessageCircle], ["browse", "Browse", Store], ["orders", "Orders", ReceiptText], ["connect", "Connect", Plug], ["profile", "Profile", UserRound]] as const;
type View = (typeof VIEWS)[number][0];

function App({ token, meta, onLogout }: { token: string; meta: Meta; onLogout: () => void }) {
  const [me, setMe] = useState<Me | null>(null);
  const [view, setView] = useState<View>("chat");
  const [toast, setToast] = useState("");
  const [cartOpen, setCartOpen] = useState(false);
  const [talking, setTalking] = useState(false);
  const genie = useGenie(token, onLogout);
  const voice = useVoice(token, genie.send);
  const onError = useCallback((e: Error) => setToast(e.message), []);
  const logout = useCallback(() => { void api("/api/auth/logout", { method: "POST", token }).catch(() => {}); onLogout(); }, [token, onLogout]);

  useEffect(() => { api<Me>("/api/me", { token }).then(setMe).catch((e) => (e.status === 401 ? onLogout() : onError(e))); }, [token, onLogout, onError]);
  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(""), 4000); return () => clearTimeout(t); }, [toast]);

  // Typed chats are answered out loud too, unless muted.
  const [sound, setSound] = useState(localStorage.getItem(SOUND) !== "off");
  const soundOn = useRef(sound);
  soundOn.current = sound && !talking;
  const speaker = useRef<AudioContext | null>(null);
  const hush = useRef(() => {});
  const { send } = genie;
  const chatSend = useCallback(async (text: string, extra?: Extra) => {
    hush.current();
    if (soundOn.current) void (speaker.current ??= new AudioContext()).resume(); // inside the click, so browsers allow sound
    const reply = await send(text, extra);
    if (soundOn.current && speaker.current && reply.text) hush.current = speak({ audio: speaker.current, token, ...reply }).stop;
    return reply;
  }, [send, token]);
  const toggleSound = () => { hush.current(); localStorage.setItem(SOUND, sound ? "off" : "on"); setSound(!sound); };
  useEffect(() => () => { hush.current(); void speaker.current?.close(); speaker.current = null; }, []);

  const openVoice = () => { hush.current(); setTalking(true); void voice.start(); };
  const closeVoice = useCallback(() => { voice.stop(); setTalking(false); }, [voice.stop]);
  const orders = Object.values(genie.orders).sort((a, b) => b.placed_at.localeCompare(a.placed_at));
  const common = { token, onError, notify: setToast };
  const profileRules = me ? [DIETS[me.diet], ...me.allergens.map((a) => `no ${label(a)}`)].join(", ") : "";
  const count = genie.cart?.item_count ?? 0;

  return (
    <div className="app">
      <header className="bar"><Logo />
        <nav aria-label="Main">{VIEWS.map(([key, text, Icon]) => (
          <button key={key} aria-current={view === key ? "page" : undefined} onClick={() => setView(key)}><Icon size={18} /><span>{text}</span>
            {view === key && <motion.i layoutId="nav" className="nav-line" />}</button>))}</nav>
        <button className="cart-pill" onClick={() => setCartOpen(true)} aria-label={`Open cart, ${count} items`}><ShoppingBag size={17} />{count ? rupees(genie.cart!.total) : "Cart"}</button>
        <ThemeToggle />
      </header>
      <main>
        <div className="main">
          {/* The chat stays mounted so a reply keeps streaming while you look elsewhere. */}
          <div hidden={view !== "chat"} className="fill"><Chat {...genie} send={chatSend} sound={sound} onSound={toggleSound} token={token} profileRules={profileRules} onVoice={openVoice} onError={onError}
            greeting={me?.name ? `What'll it be, ${me.name.split(" ")[0]}?` : "What do you feel like eating?"} /></div>
          {view === "browse" && <Browse {...common} setCart={genie.setCart} />}
          {view === "orders" && <Orders {...common} orders={orders} />}
          {view === "connect" && <Connect {...common} />}
          {view === "profile" && me && <ProfilePage me={me} meta={meta} token={token} onLogout={logout} onSaved={(m) => { setMe(m); setToast("Saved"); }} />}
        </div>
        <div className={`side ${cartOpen ? "open" : ""}`}>
          <button className="icon close" onClick={() => setCartOpen(false)} aria-label="Close cart"><X size={18} /></button>
          <Cart {...common} cart={genie.cart} orders={orders} busy={genie.busy} setCart={genie.setCart}
            onCheckout={() => { setCartOpen(false); setView("chat"); void chatSend("Checkout"); }} />
        </div>
      </main>
      <AnimatePresence>
        {talking && <VoiceRoom key="voice" voice={voice} last={genie.messages[genie.messages.length - 1]} orders={genie.orders} busy={genie.busy} onClose={closeVoice} />}
        {toast && <motion.p key="toast" className="toast" role="status" initial={{ y: 40, opacity: 0 }} animate={{ y: 0, opacity: 1 }} exit={{ y: 40, opacity: 0 }}>{toast}</motion.p>}
      </AnimatePresence>
    </div>
  );
}

function Root() {
  const [token, setToken] = useState(localStorage.getItem(KEY));
  const [meta, setMeta] = useState<Meta | null>(null);
  const [waking, setWaking] = useState(false);
  useEffect(() => {
    const slow = setTimeout(() => setWaking(true), 2500);
    let stopped = false;
    const load = () => api<Meta>("/api/meta").then((m) => { clearTimeout(slow); if (!stopped) setMeta(m); }).catch(() => { if (!stopped) setTimeout(load, 3000); });
    load();
    return () => { stopped = true; clearTimeout(slow); };
  }, []);
  const login = (t: string) => { localStorage.setItem(KEY, t); setToken(t); };
  const logout = useCallback(() => { localStorage.removeItem(KEY); setToken(null); }, []);
  const group = /^\/g\/([\w-]+)/.exec(location.pathname)?.[1];
  if (group) return <Group code={group} meta={meta} />;
  return token && meta ? <App key={token} token={token} meta={meta} onLogout={logout} /> : <Landing meta={token ? null : meta} waking={waking} onLogin={login} />;
}

createRoot(document.getElementById("root")!).render(<StrictMode><MotionConfig reducedMotion="user"><Root /></MotionConfig></StrictMode>);
