/** Hands-free conversation: listen -> think -> speak -> listen again. You can interrupt at any time. */
import { useCallback, useEffect, useRef, useState } from "react";
import { API } from "./api";

export type VoiceState = "off" | "connecting" | "listening" | "thinking" | "speaking";
type Send = (text: string) => Promise<{ text: string; language: string }>;

// Runs on the audio thread: microphone samples -> 16-bit PCM in 64 ms packets.
const WORKLET = `registerProcessor("pcm", class extends AudioWorkletProcessor {
  buffer = new Int16Array(1024); used = 0;
  process([input]) {
    for (const x of input[0] ?? []) {
      this.buffer[this.used++] = Math.max(-1, Math.min(1, x)) * 32767;
      if (this.used === 1024) { this.port.postMessage(this.buffer.slice().buffer); this.used = 0; }
    }
    return true;
  }
});`;

const wordsOf = (text: string) => text.toLowerCase().match(/[\p{L}\p{M}\p{N}]+/gu) ?? [];

export function useVoice(token: string, send: Send) {
  const [state, setStateValue] = useState<VoiceState>("off");
  const [heard, setHeard] = useState("");
  const [error, setError] = useState("");
  const level = useRef(0); // 0..1 loudness of whoever is talking; the orb reads it every frame
  const now = useRef<VoiceState>("off");
  const stopAll = useRef<() => void>(() => {});
  const stopSpeech = useRef<() => void>(() => {});
  const sendRef = useRef(send);
  sendRef.current = send;

  const setState = useCallback((s: VoiceState) => { now.current = s; setStateValue(s); }, []);

  const stop = useCallback(() => {
    stopSpeech.current();
    stopAll.current();
    stopAll.current = () => {};
    level.current = 0;
    setHeard("");
    setState("off");
  }, [setState]);

  const start = useCallback(async () => {
    setError("");
    setHeard("");
    setState("connecting");
    const cleanups: (() => void)[] = [];
    let ended = false;
    stopAll.current = () => { ended = true; cleanups.splice(0).forEach((f) => f()); };

    let media: MediaStream;
    try {
      media = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    } catch {
      setError("Genie needs your microphone. Allow it in the browser and try again.");
      return stop();
    }
    if (ended) return media.getTracks().forEach((t) => t.stop());
    const audio = new AudioContext({ sampleRate: 16000 }); // what speech recognition expects
    const speaker = new AudioContext(); // full quality for Genie's voice
    cleanups.push(() => { media.getTracks().forEach((t) => t.stop()); void audio.close(); void speaker.close(); });
    const microphone = audio.createMediaStreamSource(media);
    const meter = audio.createAnalyser();
    meter.fftSize = 512;
    microphone.connect(meter);

    const samples = new Float32Array(512);
    let frame = 0;
    let speechMeter: AnalyserNode | null = null;
    const measure = () => {
      const source = now.current === "speaking" ? speechMeter : now.current === "listening" ? meter : null;
      let loudness = 0;
      if (source) {
        source.getFloatTimeDomainData(samples);
        loudness = Math.min(1, Math.sqrt(samples.reduce((sum, x) => sum + x * x, 0) / samples.length) * 6);
      }
      level.current += (loudness - level.current) * 0.25;
      frame = requestAnimationFrame(measure);
    };
    measure();
    cleanups.push(() => cancelAnimationFrame(frame));

    let spoken: Set<string> = new Set(); // what Genie is saying, to tell an interruption from an echo
    let finalText = "";

    const speak = async (text: string, language: string) => {
      if (!text || ended) return;
      setState("speaking");
      spoken = new Set(wordsOf(text));
      await new Promise<void>((resolve) => {
        const abort = new AbortController();
        const player = new Audio();
        let url = "";
        const finish = () => { abort.abort(); player.pause(); window.speechSynthesis?.cancel(); if (url) URL.revokeObjectURL(url); stopSpeech.current = () => {}; speechMeter = null; resolve(); };
        stopSpeech.current = finish;
        const browserVoice = () => {
          if (abort.signal.aborted) return;
          if (!window.speechSynthesis) return finish();
          const line = new SpeechSynthesisUtterance(text);
          line.lang = language === "en" ? "en-IN" : "hi-IN";
          line.onend = line.onerror = finish;
          window.speechSynthesis.speak(line);
        };
        const attachMeter = () => {
          const node = speaker.createMediaElementSource(player);
          speechMeter = speaker.createAnalyser();
          speechMeter.fftSize = 512;
          node.connect(speechMeter).connect(speaker.destination);
        };
        player.onended = finish;
        void (async () => {
          try {
            const r = await fetch(`${API}/api/voice/speak`, {
              method: "POST", signal: abort.signal, headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
              body: JSON.stringify({ text: text.slice(0, 600), language }),
            });
            if (!r.ok) return browserVoice();
            const canStream = "MediaSource" in window && MediaSource.isTypeSupported("audio/mpeg");
            if (canStream) { // start talking on the first bytes instead of waiting for the whole file
              const source = new MediaSource();
              url = URL.createObjectURL(source);
              player.src = url;
              await new Promise((ok) => source.addEventListener("sourceopen", ok, { once: true }));
              const buffer = source.addSourceBuffer("audio/mpeg");
              const reader = r.body!.getReader();
              let started = false;
              for (;;) {
                const { value, done } = await reader.read();
                if (done) break;
                buffer.appendBuffer(value);
                await new Promise((ok) => buffer.addEventListener("updateend", ok, { once: true }));
                if (!started) { started = true; attachMeter(); await player.play(); }
              }
              source.endOfStream();
            } else {
              url = URL.createObjectURL(await r.blob());
              player.src = url;
              attachMeter();
              await player.play();
            }
          } catch { if (!abort.signal.aborted) browserVoice(); }
        })();
      });
    };

    const submit = async () => {
      const text = finalText.trim();
      finalText = "";
      if (!text || now.current !== "listening") return;
      setState("thinking");
      const reply = await sendRef.current(text);
      if (ended) return;
      await speak(reply.text, reply.language);
      if (ended) return;
      if (!finalText) setHeard("");
      setState("listening");
    };

    const onTranscript = (text: string, isFinal: boolean) => {
      if (now.current === "thinking") return;
      if (now.current === "speaking") {
        const fresh = wordsOf(text).filter((w) => !spoken.has(w));
        const interrupts = fresh.length >= 2 || (isFinal && /^(stop|wait|yes|no|haan|nahi|ruko)\b/i.test(text));
        if (!interrupts) return;
        stopSpeech.current();
        setState("listening");
      }
      if (isFinal) finalText = `${finalText} ${text}`;
      setHeard(isFinal ? finalText.trim() : `${finalText} ${text}`.trim());
    };

    const useBrowserRecognition = () => {
      const Recognition = (window as any).SpeechRecognition ?? (window as any).webkitSpeechRecognition;
      if (!Recognition) { setError("Voice is unavailable in this browser. You can type instead."); return stop(); }
      const recognition = new Recognition();
      recognition.lang = "en-IN";
      recognition.continuous = recognition.interimResults = true;
      recognition.onresult = (e: any) => {
        const result = e.results[e.results.length - 1];
        onTranscript(result[0].transcript, result.isFinal);
        if (result.isFinal) void submit();
      };
      recognition.onend = () => { if (!ended) recognition.start(); };
      recognition.start();
      cleanups.push(() => { recognition.onend = null; recognition.stop(); });
      setState("listening");
    };

    const connect = () => {
      const socket = new WebSocket(`${API.replace(/^http/, "ws")}/api/voice/listen`);
      socket.binaryType = "arraybuffer";
      let ready = false;
      const deadline = setTimeout(() => { if (!ready) socket.close(); }, 8000);
      cleanups.push(() => { clearTimeout(deadline); socket.onclose = null; socket.close(); });
      socket.onopen = () => socket.send(JSON.stringify({ token }));
      socket.onmessage = async ({ data }) => {
        const message = JSON.parse(data);
        if (message.type === "ready") {
          ready = true;
          const moduleUrl = URL.createObjectURL(new Blob([WORKLET], { type: "text/javascript" }));
          await audio.audioWorklet.addModule(moduleUrl);
          URL.revokeObjectURL(moduleUrl);
          if (ended) return;
          const worklet = new AudioWorkletNode(audio, "pcm");
          worklet.port.onmessage = (e) => { if (socket.readyState === WebSocket.OPEN) socket.send(e.data); };
          microphone.connect(worklet);
          cleanups.push(() => worklet.disconnect());
          setState("listening");
        } else if (message.type === "partial" || message.type === "final") onTranscript(message.text, message.type === "final");
        else if (message.type === "end") void submit();
      };
      socket.onclose = () => { if (!ended) ready ? stop() : useBrowserRecognition(); };
    };
    connect();
  }, [setState, stop, token]);

  /** Tap the orb: cut Genie off and talk. */
  const interrupt = useCallback(() => { if (now.current === "speaking") stopSpeech.current(); }, []);
  useEffect(() => () => { stopSpeech.current(); stopAll.current(); }, []);
  return { state, heard, error, level, start, stop, interrupt };
}
