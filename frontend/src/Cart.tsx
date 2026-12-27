import { AnimatePresence, motion } from "motion/react";
import { ShoppingBag, Trash2, Users } from "lucide-react";
import { useState } from "react";
import { api, rupees, type Cart as CartData, type Order } from "./api";
import { Stepper, Tracker, VegMark } from "./bits";

export function Cart({ cart, orders, token, busy, setCart, onCheckout, onError, notify }: {
  cart: CartData | null; orders: Order[]; token: string; busy: boolean; setCart: (c: CartData) => void; onCheckout: () => void;
  onError: (e: Error) => void; notify: (text: string) => void;
}) {
  const [link, setLink] = useState("");
  const live = orders.filter((o) => !["DELIVERED", "CANCELLED"].includes(o.status));
  const change = (dishId: string, quantity: number) =>
    api<CartData>(`/api/cart/items/${dishId}`, { method: "PUT", body: { quantity }, token }).then(setCart).catch(onError);
  const invite = async () => {
    try {
      const g = await api<{ code: string }>("/api/groups", { body: {}, token });
      const url = `${location.origin}/g/${g.code}`;
      setLink(url);
      await navigator.clipboard?.writeText(url).then(() => notify("Group link copied. Send it to your friends."), () => {});
    } catch (e) { onError(e as Error); }
  };
  const used = cart ? Math.min(100, (cart.total / Math.max(cart.budget, 1)) * 100) : 0;
  return (
    <aside className="cart" aria-label="Your cart">
      <header><h2>Your cart</h2>{!!cart?.items.length && (
        <button className="icon" aria-label="Empty the cart" title="Empty the cart" onClick={() => api<CartData>("/api/cart", { method: "DELETE", token }).then(setCart).catch(onError)}><Trash2 size={17} /></button>)}</header>
      {!cart?.items.length ? <div className="empty"><ShoppingBag size={30} strokeWidth={1.4} /><p>Nothing here yet. Ask Genie for something good.</p></div> : <>
        <p className="from">{cart.restaurant_name}<small>about {cart.eta_minutes} min</small></p>
        <ul><AnimatePresence initial={false}>{cart.items.map((i) => (
          <motion.li key={i.dish_id + i.added_by} layout initial={{ opacity: 0, x: 24 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: -24 }}>
            <VegMark type={i.veg_type} />
            <div><b>{i.name}</b><small>{rupees(i.unit_price)}{i.added_by && ` · ${i.added_by}`}</small></div>
            <Stepper quantity={i.quantity} name={i.name} onChange={(n) => change(i.dish_id, n)} />
            <span className="money">{rupees(i.line_total)}</span>
          </motion.li>))}</AnimatePresence></ul>
        <div className="budget"><div className="meter"><motion.i className={cart.over_budget ? "over" : ""} animate={{ width: `${used}%` }} /></div>
          <small>{cart.over_budget ? `${rupees(cart.total - cart.budget)} over your usual ${rupees(cart.budget)}` : `${rupees(cart.budget - cart.total)} left of your usual ${rupees(cart.budget)}`}</small></div>
        <p className="total"><span>Total</span><motion.b key={cart.total} initial={{ scale: 1.15 }} animate={{ scale: 1 }}>{rupees(cart.total)}</motion.b></p>
        <button className="primary wide" disabled={busy} onClick={onCheckout}>Review and order</button>
        <button className="ghost wide" onClick={invite}><Users size={16} />Order with friends</button>
        {link && <input className="share" readOnly value={link} aria-label="Group order link" onFocus={(e) => e.target.select()} />}
      </>}
      {live.map((o) => <Tracker key={o.order_id} order={o} onCancel={() => void api(`/api/orders/${o.order_id}/cancel`, { method: "POST", token }).catch(onError)} />)}
    </aside>
  );
}
