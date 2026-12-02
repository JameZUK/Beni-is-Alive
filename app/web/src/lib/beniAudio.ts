// Two-way audio with Beni over the gateway's binary WebSocket /api/audio/ws (s16le, 48 kHz, mono):
// server -> browser = Beni's microphone (played through an AudioWorklet jitter buffer),
// browser -> server = this device's microphone while "talking" (20 ms frames).
// The gateway does the Opus decode/encode with ffmpeg (beni/audio.py).
import { apiBase } from '../api/transport';

const FS = 48000;
const FRAME = 960; // 20 ms

const WORKLET = `
class BeniPlayer extends AudioWorkletProcessor {
  constructor() {
    super(); this.q = []; this.off = 0; this.buffered = 0; this.started = false;
    this.port.onmessage = (e) => {
      this.q.push(e.data); this.buffered += e.data.length;
      while (this.buffered > ${FS} * 0.4 && this.q.length > 1) {   // > 400 ms behind: drop oldest
        const d = this.q.shift(); this.buffered -= d.length - this.off; this.off = 0;
      }
    };
  }
  process(_inputs, outputs) {
    const out = outputs[0][0];
    if (!this.started) {
      if (this.buffered < ${FS} * 0.08) { out.fill(0); return true; }  // 80 ms pre-buffer
      this.started = true;
    }
    let i = 0;
    while (i < out.length && this.q.length) {
      const d = this.q[0];
      const n = Math.min(out.length - i, d.length - this.off);
      out.set(d.subarray(this.off, this.off + n), i);
      i += n; this.off += n; this.buffered -= n;
      if (this.off >= d.length) { this.q.shift(); this.off = 0; }
    }
    if (i < out.length) { out.fill(0, i); this.started = false; }  // underrun: re-buffer
    return true;
  }
}
registerProcessor('beni-player', BeniPlayer);
class BeniCapture extends AudioWorkletProcessor {
  constructor() { super(); this.buf = new Float32Array(${FRAME}); this.n = 0; }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {
      this.buf[this.n++] = ch[i];
      if (this.n === ${FRAME}) { this.port.postMessage(this.buf.slice(0)); this.n = 0; }
    }
    return true;
  }
}
registerProcessor('beni-capture', BeniCapture);
`;

function audioWsUrl(loc: { protocol: string; host: string } = globalThis.location): string {
  return `${loc.protocol === 'https:' ? 'wss:' : 'ws:'}//${loc.host}${apiBase()}/audio/ws`;
}

/** Linear resampler (only used if the browser ignored sampleRate: 48000). */
function resample(x: Float32Array<ArrayBuffer>, from: number, to: number): Float32Array<ArrayBuffer> {
  if (from === to) return x;
  const n = Math.round((x.length * to) / from);
  const y = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    const p = (i * from) / to;
    const j = Math.floor(p);
    const f = p - j;
    y[i] = (x[j] ?? 0) * (1 - f) + (x[j + 1] ?? x[j] ?? 0) * f;
  }
  return y;
}

export type BeniAudioState = 'off' | 'connecting' | 'listening' | 'talking' | 'error';

export class BeniAudio {
  private ctx?: AudioContext;
  private ws?: WebSocket;
  private player?: AudioWorkletNode;
  private capture?: AudioWorkletNode;
  private mic?: MediaStream;
  private micSrc?: MediaStreamAudioSourceNode;
  private sink?: GainNode;
  state: BeniAudioState = 'off';
  error = '';
  level = 0; // RMS of Beni's audio, 0..1
  micLevel = 0;
  onChange?: () => void;

  private set(s: BeniAudioState, err = '') {
    this.state = s;
    this.error = err;
    this.onChange?.();
  }

  private starting?: Promise<void>;

  /** Must be called from a user gesture (iOS needs it to start audio). One start at a time: a press and its
   *  release both used to start one (two AudioContexts, two sockets, the first never closed). */
  start(): Promise<void> {
    if (this.ws) return Promise.resolve();
    if (!this.starting) this.starting = this.doStart().finally(() => (this.starting = undefined));
    return this.starting;
  }

  private async doStart(): Promise<void> {
    this.set('connecting');
    try {
      this.ctx = new AudioContext({ sampleRate: FS, latencyHint: 'interactive' });
      await this.ctx.resume();
      const url = URL.createObjectURL(new Blob([WORKLET], { type: 'application/javascript' }));
      await this.ctx.audioWorklet.addModule(url);
      URL.revokeObjectURL(url);
      this.player = new AudioWorkletNode(this.ctx, 'beni-player', { outputChannelCount: [1] });
      this.player.connect(this.ctx.destination);
    } catch (e) {
      this.stop();
      this.set('error', `Audio not available: ${(e as Error).message}`);
      return;
    }
    const ws = new WebSocket(audioWsUrl());
    ws.binaryType = 'arraybuffer';
    this.ws = ws;
    ws.onopen = () => this.set('listening');
    ws.onclose = () => {
      if (this.ws === ws) {
        this.stop();
        this.set('error', 'Audio connection closed (is Beni connected?)');
      }
    };
    ws.onmessage = (e) => {
      if (!(e.data instanceof ArrayBuffer) || !this.player || !this.ctx) return;
      const i16 = new Int16Array(e.data);
      let f32: Float32Array<ArrayBuffer> = new Float32Array(i16.length);
      let acc = 0;
      for (let i = 0; i < i16.length; i++) {
        f32[i] = i16[i] / 32768;
        acc += f32[i] * f32[i];
      }
      this.level = Math.sqrt(acc / Math.max(1, i16.length));
      f32 = resample(f32, FS, this.ctx.sampleRate);
      this.player.port.postMessage(f32, [f32.buffer]);
    };
  }

  private sending = false;

  /** Push-to-talk. The microphone is opened on the first press and kept open while the intercom is on, so
   *  later presses only gate sending (re-opening it per press lost the first words). */
  private wantTalk = false;

  async talk(on: boolean): Promise<void> {
    // the latest press/release wins: a release that lands while the mic permission prompt or the audio
    // start-up is pending must not be overridden when they finish (the mic stayed live on Beni's speaker)
    this.wantTalk = on;
    if (!on) this.sending = false;
    if (!this.ws || !this.ctx) await this.start();
    const ws = this.ws;
    const ctx = this.ctx;
    if (!ws || !ctx) return;
    if (on) {
      if (!this.mic && !(await this.openMic(ctx, ws))) return;
      if (!this.wantTalk || this.ws !== ws) return; // released (or stopped) meanwhile
      this.sending = true;
      if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'talk', on: true }));
      this.set('talking');
    } else {
      this.sending = false;
      if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'talk', on: false }));
      if (this.state === 'talking') this.set('listening');
    }
  }

  private async openMic(ctx: AudioContext, ws: WebSocket): Promise<boolean> {
    try {
      this.mic = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    } catch (e) {
      this.set('error', `Microphone blocked: ${(e as Error).message}`);
      return false;
    }
    try {
      this.micSrc = ctx.createMediaStreamSource(this.mic);
      this.capture = new AudioWorkletNode(ctx, 'beni-capture');
      this.sink = ctx.createGain();
      this.sink.gain.value = 0; // keep the capture node pulled without hearing yourself
      this.micSrc.connect(this.capture).connect(this.sink).connect(ctx.destination);
    } catch (e) {
      // e.g. Firefox: a mic at another sample rate than the context. Don't leave the mic open behind it.
      this.releaseMic();
      this.set('error', `Microphone not usable: ${(e as Error).message}`);
      return false;
    }
    this.capture.port.onmessage = (e: MessageEvent<Float32Array<ArrayBuffer>>) => {
      const f = resample(e.data, ctx.sampleRate, FS);
      const i16 = new Int16Array(f.length);
      let acc = 0;
      for (let i = 0; i < f.length; i++) {
        const v = Math.max(-1, Math.min(1, f[i]));
        i16[i] = v * 32767;
        acc += v * v;
      }
      this.micLevel = this.sending ? Math.sqrt(acc / Math.max(1, f.length)) : 0;
      if (this.sending && ws.readyState === WebSocket.OPEN) ws.send(i16.buffer);
    };
    return true;
  }

  private releaseMic() {
    this.sending = false;
    this.capture?.port.close();
    this.capture?.disconnect();
    this.micSrc?.disconnect();
    this.sink?.disconnect();
    this.mic?.getTracks().forEach((t) => t.stop());
    this.capture = this.micSrc = this.sink = this.mic = undefined;
    this.micLevel = 0;
  }

  stop(): void {
    const ws = this.ws;
    this.ws = undefined;
    this.releaseMic();
    try {
      ws?.close();
    } catch {
      /* already closed */
    }
    this.player?.disconnect();
    this.player = undefined;
    void this.ctx?.close().catch(() => undefined);
    this.ctx = undefined;
    this.level = 0;
    if (this.state !== 'error') this.set('off');
  }
}
