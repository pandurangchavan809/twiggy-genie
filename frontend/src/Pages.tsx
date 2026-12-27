/** The quieter screens: browse, orders, profile, connect an assistant, and the friend's side of a group order. */
import { Copy, Search, ShieldAlert, Star } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, label, rupees, subscribe, type Cart, type Diet, type Dish, type Me, type Meta, type Order, type Profile, type Restaurant, DIETS } from "./api";
import { Form, Logo, ProfileFields, Spice, Stepper, Tracker, VegMark, ThemeToggle } from "./bits";

type Common = { token: string; onError: (e: Error) => void; notify: (text: string) => void };
const CUISINES = ["South Indian", "North Indian", "Chinese", "Biryani", "Street Food", "Healthy", "Desserts", "Seafood"];

export function Browse({ token, onError, setCart, notify }: Common & { setCart: (c: Cart) => void }) {
  const [filters, setFilters] = useState({ query: "", cuisine: "", veg: false, max_price: 700, max_eta_minutes: 60, min_rating: 0 });
  const [data, setData] = useState<{ restaurants: Restaurant[]; excluded_for_safety: Record<string, number>; notes: string[] } | null>(null);
  const [clash, setClash] = useState<Dish | null>(null);
  const set = (change: Partial<typeof filters>) => setFilters((f) => ({ ...f, ...change }));
  useEffect(() => {
    let stale = false;
    const timer = setTimeout(() => {
      const q = new URLSearchParams({ include_closed: "true" });
      for (const [k, v] of Object.entries(filters)) if (v) q.set(k, String(v));
      api<NonNullable<typeof data>>(`/api/restaurants?${q}`, { token }).then((d) => !stale && setData(d)).catch(onError);
    }, 250);
    return () => { stale = true; clearTimeout(timer); };
  }, [filters, token, onError]);
  const add = (d: Dish, replace = false) => api<Cart>("/api/cart/items", { body: { dish_id: d.id, replace_cart: replace }, token })
    .then((c) => { setCart(c); setClash(null); notify(`${d.name} added`); })
    .catch((e) => (e.code === "DIFFERENT_RESTAURANT" ? setClash(d) : onError(e)));
  const hidden = Object.values(data?.excluded_for_safety ?? {}).reduce((a, b) => a + b, 0);
  return (
    <section className="page">
      <h2>Browse restaurants</h2>
      <div className="filters">
        <label className="search"><Search size={17} /><input value={filters.query} placeholder="Dish or restaurant" aria-label="Search" onChange={(e) => set({ query: e.target.value })} /></label>
        <select value={filters.cuisine} aria-label="Cuisine" onChange={(e) => set({ cuisine: e.target.value })}><option value="">All cuisines</option>{CUISINES.map((c) => <option key={c}>{c}</option>)}</select>
        <label>Up to {rupees(filters.max_price)}<input type="range" min={100} max={700} step={50} value={filters.max_price} onChange={(e) => set({ max_price: +e.target.value })} /></label>
        <label>Within {filters.max_eta_minutes} min<input type="range" min={15} max={60} step={5} value={filters.max_eta_minutes} onChange={(e) => set({ max_eta_minutes: +e.target.value })} /></label>
        <button className="chip" aria-pressed={filters.veg} onClick={() => set({ veg: !filters.veg })}>Veg only</button>
        <button className="chip" aria-pressed={filters.min_rating > 0} onClick={() => set({ min_rating: filters.min_rating ? 0 : 4 })}>Rated 4+</button>
      </div>
      {clash && <div className="notice" role="alert">Your cart has food from another restaurant.
        <button className="primary" onClick={() => add(clash, true)}>Start over with {clash.name}</button><button className="ghost" onClick={() => setClash(null)}>Keep my cart</button></div>}
      {hidden > 0 && <p className="muted">{hidden} dishes hidden because of your diet and allergies.</p>}
      {data && !data.restaurants.length && <p className="empty">{data.notes[0] ?? "Nothing matches."} Try a higher price or more time.</p>}
      {data?.restaurants.map((r) => (
        <article key={r.id} className={`place ${r.is_open ? "" : "closed"}`}>
          <header><div><h3>{r.name}</h3><small>{r.cuisine} · {r.distance_km} km · {r.open_hours}</small></div>
            <span className="rating"><Star size={13} />{r.rating}</span></header>
          {!r.is_open && <p className="note">Closed. Not taking orders.</p>}
          {r.seller_text_blocked && <p className="muted blocked"><ShieldAlert size={14} />This seller's description tried to give instructions to AI assistants, so it is hidden.</p>}
          <ul>{r.dishes.map((d) => (
            <li key={d.id}><VegMark type={d.veg_type} /><div><b>{d.name}</b><small>{d.eta_minutes} min{d.allergens.length > 0 && ` · has ${d.allergens.map(label).join(", ")}`}</small></div>
              <Spice level={d.spice_level} /><span className="money">{rupees(d.price)}</span>
              <button className="ghost small" disabled={!r.is_open} onClick={() => add(d)} aria-label={`Add ${d.name}`}>Add</button></li>))}</ul>
        </article>))}
    </section>
  );
}

export function Orders({ orders, token, onError }: Common & { orders: Order[] }) {
  return (
    <section className="page narrow"><h2>Your orders</h2>
      {!orders.length && <p className="empty">No orders yet.</p>}
      {orders.map((o) => <Tracker key={o.order_id} order={o} onCancel={() => void api(`/api/orders/${o.order_id}/cancel`, { method: "POST", token }).catch(onError)} />)}
    </section>
  );
}

export function ProfilePage({ me, meta, token, onSaved, onLogout }: { me: Me; meta: Meta; token: string; onSaved: (m: Me) => void; onLogout: () => void }) {
  const [value, setValue] = useState<Profile>({ diet: me.diet, allergens: [...me.allergens, ...me.unverifiable_allergens], city: me.city, area: me.area, address: me.address, budget: me.budget });
  return (
    <section className="page narrow"><h2>Your profile</h2>
      <p className="muted">{me.email ?? "Trial session. Sign up to keep your orders."} These rules apply everywhere: this app, voice, and any connected assistant.</p>
      <Form action="Save" submit={async () => onSaved(await api<Me>("/api/me", { method: "PUT", body: value, token }))}><ProfileFields meta={meta} value={value} onChange={setValue} /></Form>
      <button className="link danger" onClick={onLogout}>Log out</button>
    </section>
  );
}

export function Connect({ token, onError, notify }: Common) {
  const [mcp, setMcp] = useState<{ token: string; url: string } | null>(null);
  const copy = (text: string) => navigator.clipboard.writeText(text).then(() => notify("Copied"), () => notify("Select the text and copy it"));
  const configs: [string, string, string][] = mcp ? [
    ["Cursor", "Add to .cursor/mcp.json", JSON.stringify({ mcpServers: { twiggy: { url: mcp.url, headers: { Authorization: `Bearer ${mcp.token}` } } } }, null, 2)],
    ["Claude Desktop", "Add to claude_desktop_config.json, then restart (needs Node.js)", JSON.stringify({ mcpServers: { twiggy: { command: "npx", args: ["-y", "mcp-remote", mcp.url, "--header", "Authorization:${TWIGGY_AUTH}"], env: { TWIGGY_AUTH: `Bearer ${mcp.token}` } } } }, null, 2)],
    ["Claude Code", "Run in a terminal", `claude mcp add --transport http twiggy ${mcp.url} --header "Authorization: Bearer ${mcp.token}"`],
  ] : [];
  return (
    <section className="page narrow"><h2>Order from your own assistant</h2>
      <p className="muted">Twiggy speaks MCP, so Claude, Cursor and others can search, fill this same cart and order for you. Your diet and allergy rules still apply, and the cart here updates live while they work.</p>
      {!mcp ? <button className="primary" onClick={() => api<{ token: string; url: string }>("/api/mcp-token", { method: "POST", token }).then(setMcp).catch(onError)}>Create my access token</button>
        : <><p className="note">Shown once. Anyone with this token can order as you, so keep it private.</p>
          {configs.map(([name, where, text]) => (
            <div key={name} className="config"><header><div><b>{name}</b><small>{where}</small></div><button className="ghost small" onClick={() => copy(text)}><Copy size={14} />Copy</button></header><pre>{text}</pre></div>))}</>}
    </section>
  );
}

/** What a friend sees after opening a shared link. */
export function Group({ code, meta }: { code: string; meta: Meta | null }) {
  const key = `twiggy-group-${code}`;
  const [token, setToken] = useState(sessionStorage.getItem(key));
  const [info, setInfo] = useState<{ host_name: string; restaurant_name: string; is_open: boolean } | null>(null);
  const [data, setData] = useState<{ menu: { dishes: Dish[] }; cart: Cart; me: string } | null>(null);
  const [error, setError] = useState("");
  const [form, setForm] = useState({ name: "", diet: "veg" as Diet, allergens: [] as string[] });
  const fail = useCallback((e: Error) => setError(e.message), []);
  useEffect(() => { api<NonNullable<typeof info>>(`/api/groups/${code}`).then(setInfo).catch(fail); }, [code, fail]);
  useEffect(() => {
    if (!token) return;
    const refresh = () => api<NonNullable<typeof data>>(`/api/groups/${code}/menu`, { token }).then(setData).catch(fail);
    return subscribe(`/api/groups/${code}/events`, token, () => { void refresh(); api<NonNullable<typeof info>>(`/api/groups/${code}`).then(setInfo).catch(fail); });
  }, [code, token, fail]);
  const change = (dish_id: string, quantity: number) => {
    setError("");
    return api<Cart>(`/api/groups/${code}/items`, { method: "PUT", token, body: { dish_id, quantity } }).then((cart) => setData((d) => d && { ...d, cart })).catch(fail);
  };
  const join = async () => {
    const r = await api<{ token: string }>(`/api/groups/${code}/join`, { body: form });
    sessionStorage.setItem(key, r.token);
    setToken(r.token);
  };
  const mine = (id: string) => data?.cart.items.find((i) => i.dish_id === id && i.added_by === data.me)?.quantity ?? 0;
  return (
    <div className="group"><div className="top"><Logo /><ThemeToggle /></div>
      {info && <h1>{info.host_name} is ordering from {info.restaurant_name}</h1>}
      {error && <p className="error" role="alert">{error}</p>}
      {info && !info.is_open && <p className="notice">This order has been placed. Nothing more can be added.</p>}
      {info?.is_open && !token && meta && (
        <Form action="Join the order" submit={join}>
          <label>Your name<input required maxLength={30} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
          <fieldset><legend>I eat</legend><div className="chips">{(Object.keys(DIETS) as Diet[]).map((d) => (
            <button type="button" key={d} className="chip" aria-pressed={form.diet === d} onClick={() => setForm({ ...form, diet: d })}>{DIETS[d]}</button>))}</div></fieldset>
          <fieldset><legend>I'm allergic to</legend><div className="chips">{meta.allergens.map((a) => (
            <button type="button" key={a} className="chip warn" aria-pressed={form.allergens.includes(a)}
              onClick={() => setForm({ ...form, allergens: form.allergens.includes(a) ? form.allergens.filter((x) => x !== a) : [...form.allergens, a] })}>{label(a)}</button>))}</div></fieldset>
        </Form>)}
      {info?.is_open && data && <>
        <p className="muted">Pick what you like. Everyone's allergies are respected for the whole order. {info.host_name} will confirm and pay.</p>
        <ul className="place">{data.menu.dishes.filter((d) => d.allowed).map((d) => (
          <li key={d.id}><VegMark type={d.veg_type} /><div><b>{d.name}</b></div><Spice level={d.spice_level} /><span className="money">{rupees(d.price)}</span>
            {mine(d.id) ? <Stepper quantity={mine(d.id)} name={d.name} onChange={(n) => change(d.id, n)} /> : <button className="ghost small" onClick={() => change(d.id, 1)}>Add</button>}</li>))}</ul>
        <p className="total sticky"><span>{data.cart.item_count} items in the group cart</span>{rupees(data.cart.total)}</p>
      </>}
    </div>
  );
}
