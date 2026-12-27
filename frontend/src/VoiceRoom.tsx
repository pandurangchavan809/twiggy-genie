/** Full-screen conversation. Everything said also lands in the chat behind it. */
import { AnimatePresence, motion } from "motion/react";
import { X } from "lucide-react";
import { useEffect } from "react";
import type { Order } from "./api";
import { Tracker } from "./bits";
import { OptionCards, PreviewCard } from "./Chat";
import { Orb } from "./Orb";
import type { Message } from "./useGenie";
import type { useVoice } from "./useVoice";

const HINT = { off: "Tap Genie to start", connecting: "Getting ready…", listening: "I'm listening", thinking: "Let me look…", speaking: "Talk any time to interrupt" };

export function VoiceRoom({ voice, last, orders, busy, send, onClose }: {
  voice: ReturnType<typeof useVoice>; last?: Message; orders: Record<string, Order>; busy: boolean;
  send: (text: string, extra?: { confirmation_id?: string; dish_id?: string }) => Promise<unknown>; onClose: () => void;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [onClose]);
  const reply = last?.role === "genie" ? last : undefined;
  const caption = voice.state === "listening" && voice.heard ? voice.heard : reply?.text || voice.heard;
  return (
    <motion.div className="voice" role="dialog" aria-modal="true" aria-label="Talking to Genie" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
      <button className="icon close" onClick={onClose} aria-label="Close voice" autoFocus><X /></button>
      <motion.button className="orb-button" onClick={() => (voice.state === "off" ? void voice.start() : voice.interrupt())}
        aria-label={voice.state === "off" ? "Start talking" : "Interrupt Genie"} initial={{ scale: 0.6 }} animate={{ scale: 1 }} transition={{ type: "spring", damping: 14 }}>
        <Orb size={300} state={voice.state} level={voice.level} />
      </motion.button>
      <p className="hint" aria-live="polite">{voice.error || HINT[voice.state]}</p>
      <AnimatePresence mode="wait">
        <motion.p key={voice.state === "listening" && voice.heard ? "you" : "genie"} className="caption" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}>
          {caption || "Try “something spicy under 300”"}</motion.p>
      </AnimatePresence>
      <div className="voice-cards">
        {reply?.options && <OptionCards options={reply.options} disabled={busy} onPick={(o) => void send(`Add ${o.name}`, { dish_id: o.id })} />}
        {(reply?.preview || reply?.second) && <PreviewCard preview={reply.preview} second={reply.second} active={!busy}
          onYes={(id) => void send("Yes, place it", { confirmation_id: id })} onNo={() => void send("No")} />}
        {reply?.orderId && orders[reply.orderId] && <Tracker order={orders[reply.orderId]} />}
      </div>
    </motion.div>
  );
}
