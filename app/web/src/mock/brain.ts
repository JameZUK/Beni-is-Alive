// In-browser stand-in for the gateway's brain (beni/brain.py) so Talk, Home and Beni's face can be built
// and checked without a robot: asynchronous turns that go thinking -> look -> move -> speaking, a follow-up
// listening window afterwards, settings, and voices.
type Obj = Record<string, unknown>;

interface Step {
  tool: string;
  input: Obj;
  ts: number;
  done: boolean;
  error?: boolean;
  result?: string;
}

const VOICES = ['bf_alice', 'bf_emma', 'bf_isabella', 'bf_lily', 'bm_daniel', 'bm_fable', 'bm_george', 'bm_lewis', 'af_heart', 'am_michael'];

function describe(id: string) {
  const [lang, name] = id.split('_');
  return {
    id,
    label: name.charAt(0).toUpperCase() + name.slice(1),
    accent: lang[0] === 'b' ? 'British' : 'American',
    gender: lang[1] === 'f' ? 'female' : 'male',
  };
}

const REPLIES: [RegExp, string, Step['tool'][]][] = [
  [/see|look/i, 'I can see the cosy living room: a wooden chest with a toy rocket on it, and the sofa by the window.', ['look']],
  [/come|drive|explore|go/i, 'Off I go! I rolled about a metre towards you and stopped short of the rug. Nice and clear here.', ['look', 'move', 'move']],
  [/jump|flip|trick/i, 'Ta-da! One jump, landed perfectly. Want a flip next?', ['look', 'stunt']],
  [/battery|status/i, 'I’m at 68 percent and resting, so plenty of energy for an adventure.', ['get_status']],
];

const PERSONALITIES = [
  { id: 'cheeky', label: 'Cheeky Beni', emoji: '😜', hint: 'the default', voice: null, fx: false },
  { id: 'tyrant', label: 'Tin-can tyrant', emoji: '🛸', hint: 'Dalek-ish', voice: 'bm_george', fx: true },
  { id: 'grump', label: 'Grumpy bot', emoji: '🙄', hint: 'sarcastic', voice: 'am_onyx', fx: false },
  { id: 'computer', label: 'War-room computer', emoji: '💾', hint: 'WarGames-ish', voice: 'am_michael', fx: true },
  { id: 'starship', label: 'Starship officer', emoji: '🚀', hint: 'Star Trek-ish', voice: 'bm_lewis', fx: true },
];

export class MockBrain {
  settings = { voice: 'bf_emma', effort: 'low', speed: 1, gear: 'low', listening: true, chimes: true };
  log: Obj[] = [
    { ts: Date.now() - 600000, kind: 'heard', text: 'Beni, what can you see?', source: 'voice' },
    {
      ts: Date.now() - 594000,
      kind: 'beni',
      text: 'I can see the fireplace with the shiny brass coal bucket, and someone relaxing on the sofa.',
      actions: [{ tool: 'look', input: {}, error: false, result: 'Camera frame, 12 ms old.' }],
    },
  ];
  turn: Obj | null = null;
  followUntil = 0;
  hearingUntil = 0;
  turns = 1;

  status() {
    const now = Date.now();
    return {
      enabled: true,
      model: 'claude-opus-5-5',
      effort: this.settings.effort,
      settings: { ...this.settings },
      turn: this.turn,
      ear: { listening: this.settings.listening, hearing: now < this.hearingUntil, transcribing: false, followup_until: now < this.followUntil ? this.followUntil : null },
      listening: this.settings.listening,
      busy: !!this.turn,
      last_error: null,
      log: this.log.slice(-30),
      overheard: [{ ts: now - 40000, text: 'What time is dinner?' }],
      turns: this.turns,
    };
  }

  private stopped = false;
  /** A fake photo for look steps (an inline SVG, since <img> loads bypass the mock transport). */
  private shot(n: number): string {
    const svg = `<svg xmlns='http://www.w3.org/2000/svg' width='320' height='180'><rect width='320' height='180' fill='%23${n % 2 ? '6a8caf' : 'c98d5c'}'/><circle cx='${80 + n * 40}' cy='90' r='34' fill='%23ffd8a8'/><text x='16' y='166' font-size='18' fill='white'>Beni's camera ${n}</text></svg>`;
    return `data:image/svg+xml;utf8,${svg}`;
  }

  private async run(text: string, source: string) {
    this.stopped = false;
    const [, reply, tools] = REPLIES.find(([re]) => re.test(text)) ?? [null, 'Ooh, good question! I had a think and a little look around, and everything seems calm here.', ['look']];
    this.log.push({ ts: Date.now(), kind: source === 'text' ? 'user' : 'heard', text, source });
    const steps: Step[] = [];
    this.turn = { id: Date.now(), text, source, started: Date.now(), phase: 'thinking', steps };
    const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
    await wait(1100);
    const actions: Obj[] = [];
    let shots = 0;
    for (const tool of tools) {
      if (this.stopped) break;
      const input: Obj = tool === 'move' ? { forward: 0.8, distance_m: 1 } : tool === 'stunt' ? { action: 'jump' } : {};
      const step: Step = { tool, input, ts: Date.now(), done: false };
      steps.push(step);
      this.turn.phase = 'acting';
      await wait(tool === 'move' ? 1800 : 900);
      const result =
        tool === 'move' ? 'You drove 0.98 m forward in 2.6 s (forward 0.8, target 1.00 m), top speed 41 cm/s.' : tool === 'stunt' ? 'Sent jump. Beni measured: wheels up to 406 cm/s. Beni did it.' : tool === 'look' ? 'Camera frame, 9 ms old.' : 'Battery 68%. Body: folded.';
      const images = tool === 'look' ? [this.shot(++shots)] : undefined;
      Object.assign(step, { done: true, error: false, result, images });
      actions.push({ tool, input, error: false, result, images });
      this.turn.phase = 'thinking';
      await wait(600);
    }
    this.turn.phase = 'speaking';
    if (this.stopped) {
      this.log.push({ ts: Date.now(), kind: 'beni', text: "Okay, I've stopped.", actions, stopped: true });
      this.turn = null;
      return;
    }
    this.log.push({ ts: Date.now(), kind: 'beni', text: reply, actions, sounds: [{ id: 'boing', label: 'Boing', emoji: '🪀' }] });
    await wait(Math.min(4000, 400 + reply.length * 35));
    this.turn = null;
    this.turns += 1;
    this.followUntil = Date.now() + 10000;
  }

  /** A gesture or touch (mock/senses.ts): a note in the chat, then Claude's line if it reacts. */
  sense(ev: { id: number; key: string; kind: string; code: number; name: string; icon: string; sim: boolean; did?: string | null }, reply: string | null) {
    const sense = { id: ev.id, key: ev.key, kind: ev.kind, code: ev.code, name: ev.name, icon: ev.icon, sim: ev.sim };
    this.log.push({ ts: Date.now(), kind: 'sense', text: ev.name, source: 'sense', sense, ...(ev.did ? { did: ev.did } : {}) });
    if (!reply) return;
    this.turn = { id: Date.now(), text: `[Sensed: ${ev.name}]`, source: 'sense', started: Date.now(), phase: 'thinking', steps: [] };
    setTimeout(() => {
      this.log.push({ ts: Date.now(), kind: 'beni', text: reply, actions: [], sounds: [{ id: 'r2_happy', label: 'Happy beeps', emoji: '🤖' }] });
      this.turn = null;
      this.turns += 1;
    }, 1400);
  }

  handle(method: string, p: string, body: unknown): { status: number; body: unknown } | null {
    const b = (body ?? {}) as Obj;
    if (method === 'GET' && p === '/brain') return { status: 200, body: this.status() };
    if (method === 'POST' && p === '/brain/ask') {
      const text = String(b.text ?? '').trim();
      if (!text) return { status: 409, body: { detail: 'nothing to ask' } };
      if (this.turn) return { status: 409, body: { detail: 'Beni is still busy with the last request' } };
      void this.run(text, 'text');
      return { status: 200, body: { accepted: true, text } };
    }
    if (method === 'POST' && p === '/brain/ask_audio') {
      if (this.turn) return { status: 409, body: { detail: 'Beni is still busy with the last request' } };
      const heard = 'Can you come over here and say hello?';
      void this.run(heard, 'ptt');
      return { status: 200, body: { heard, accepted: true } };
    }
    if (method === 'POST' && p === '/brain/listen') {
      this.settings.listening = !!b.on;
      if (b.on) this.hearingUntil = Date.now() + 2500;
      return { status: 200, body: this.status() };
    }
    if (method === 'POST' && p === '/brain/stop') {
      const busy = !!this.turn;
      this.stopped = busy;
      if (busy) this.log.push({ ts: Date.now(), kind: 'system', text: 'Stop pressed: stopping' });
      return { status: 200, body: { stopped: busy, status: this.status() } };
    }
    if (method === 'POST' && p === '/brain/reset') {
      this.log.push({ ts: Date.now(), kind: 'system', text: 'conversation reset' });
      return { status: 200, body: this.status() };
    }
    if (p === '/brain/settings') {
      if (method === 'POST') Object.assign(this.settings, b);
      return { status: 200, body: { settings: { ...this.settings }, efforts: ['low', 'medium', 'high', 'xhigh', 'max'], gears: ['low', 'medium', 'high'], voices: VOICES.map(describe), personalities: PERSONALITIES } };
    }
    if (method === 'POST' && p === '/voice/say') return { status: 200, body: { ok: true, text: b.text, voice: b.voice ?? this.settings.voice, seconds: 1.4 } };
    return null;
  }
}
