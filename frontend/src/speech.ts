/** Genie's voice: raw audio is played as it arrives, so the first word is heard within about a second. */
import { API } from "./api";

const RATE = 24000; // what /api/voice/speak sends: 16-bit mono samples

export type Speech = { done: Promise<void>; stop: () => void };
type Options = { audio: AudioContext; token: string; text: string; language: string; onStart?: (meter: AnalyserNode | null) => void };

export function speak({ audio, token, text, language, onStart }: Options): Speech {
  const abort = new AbortController();
  const meter = audio.createAnalyser();
  meter.fftSize = 512;
  meter.connect(audio.destination);
  let finish = () => {};
  const done = new Promise<void>((resolve) => { finish = resolve; });
  const stop = () => { abort.abort(); meter.disconnect(); window.speechSynthesis?.cancel(); finish(); };

  const browserVoice = () => {
    if (abort.signal.aborted) return;
    if (!window.speechSynthesis) return stop();
    const line = new SpeechSynthesisUtterance(text);
    line.lang = language === "en" ? "en-IN" : "hi-IN";
    line.onstart = () => onStart?.(null);
    line.onend = line.onerror = stop;
    window.speechSynthesis.speak(line);
  };

  const stream = async () => {
    let playUntil = 0; // when the audio queued so far runs out
    const queue = (samples: Int16Array) => {
      const buffer = audio.createBuffer(1, samples.length, RATE);
      buffer.getChannelData(0).set(Float32Array.from(samples, (s) => s / 32768));
      const node = audio.createBufferSource();
      node.buffer = buffer;
      node.connect(meter);
      if (!playUntil) onStart?.(meter);
      playUntil = Math.max(playUntil, audio.currentTime + 0.12); // a small cushion against network jitter
      node.start(playUntil);
      playUntil += buffer.duration;
    };
    try {
      // A browser may keep audio paused until a click. Do not wait on it for ever.
      await Promise.race([audio.resume(), new Promise((ok) => setTimeout(ok, 500))]);
      if (audio.state !== "running") return browserVoice();
      const r = await fetch(`${API}/api/voice/speak`, {
        method: "POST", signal: abort.signal, headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({ text: text.slice(0, 600), language }),
      });
      if (!r.ok) return browserVoice();
      const reader = r.body!.getReader();
      let pending = new Uint8Array(0);
      for (;;) {
        const { value, done: ended } = await reader.read();
        if (value) {
          const all = new Uint8Array(pending.length + value.length);
          all.set(pending); all.set(value, pending.length);
          pending = all;
        }
        const usable = pending.length & ~1; // a network chunk can end in the middle of a sample
        if (usable >= RATE / 5 || (ended && usable)) { // 100 ms at a time
          queue(new Int16Array(pending.slice(0, usable).buffer));
          pending = pending.slice(usable);
        }
        if (ended) break;
      }
      if (!playUntil) return browserVoice();
      setTimeout(stop, Math.max(0, playUntil - audio.currentTime) * 1000 + 80);
    } catch { if (!abort.signal.aborted) (playUntil ? stop : browserVoice)(); }
  };
  void stream();
  return { done, stop };
}
