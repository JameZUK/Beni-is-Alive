// A game controller as Beni's remote (the official app maps one too): the Gamepad API, standard layout.
//   left stick  drive (up = forward, sideways = turn)      right stick  head (sideways) and pitch (up/down)
//   B / circle  STOP (e-stop), at once                     LB / RB      lean left / right while held
//   D-pad up/down  stand taller / lower                     A (hold 1 s) jump      Y (hold 1 s) flip forward
//   X (hold 1 s) flip backward                             Start (hold 2 s) stand up / sit down
export interface PadState {
  id: string;
  axes: number[];
  pressed: boolean[];
}

export function readPad(): PadState | null {
  const pads = typeof navigator !== 'undefined' && navigator.getGamepads ? navigator.getGamepads() : [];
  for (const p of pads ?? []) {
    if (p && p.connected) return { id: p.id, axes: [...p.axes], pressed: p.buttons.map((b) => b.pressed || b.value > 0.5) };
  }
  return null;
}

export const BTN = { A: 0, B: 1, X: 2, Y: 3, LB: 4, RB: 5, LT: 6, RT: 7, BACK: 8, START: 9, UP: 12, DOWN: 13, LEFT: 14, RIGHT: 15 } as const;

/** Stick dead zone and a gentle curve, like the on-screen joystick. */
export function stick(v: number, dead = 0.12): number {
  const a = Math.abs(v);
  if (a < dead) return 0;
  return Math.sign(v) * ((a - dead) / (1 - dead)) ** 1.3;
}

export type PadAction = 'estop' | 'jump' | 'flip_forward' | 'flip_backward' | 'stand_toggle' | 'taller' | 'lower';

/** Turns raw pad frames into drive axes and one-shot actions (holds for the risky ones). */
export class PadMapper {
  private down: Record<number, number> = {};
  private fired: Record<number, boolean> = {};
  private prev: boolean[] = [];

  update(p: PadState, now: number): { axes: Record<string, number>; actions: PadAction[] } {
    const ax = (i: number) => stick(p.axes[i] ?? 0);
    const axes: Record<string, number> = { forward: -ax(1), turn: ax(0), pan: ax(2), pitch: -ax(3), roll: 0 };
    if (p.pressed[BTN.LB]) axes.roll = -0.6;
    if (p.pressed[BTN.RB]) axes.roll = 0.6;
    const actions: PadAction[] = [];
    const edge = (b: number) => !!p.pressed[b] && !this.prev[b];
    if (edge(BTN.B)) actions.push('estop');
    if (edge(BTN.UP)) actions.push('taller');
    if (edge(BTN.DOWN)) actions.push('lower');
    const hold = (b: number, ms: number, a: PadAction) => {
      if (p.pressed[b]) {
        this.down[b] ??= now;
        if (!this.fired[b] && now - this.down[b] >= ms) {
          this.fired[b] = true;
          actions.push(a);
        }
      } else {
        delete this.down[b];
        this.fired[b] = false;
      }
    };
    hold(BTN.A, 1000, 'jump');
    hold(BTN.Y, 1000, 'flip_forward');
    hold(BTN.X, 1000, 'flip_backward');
    hold(BTN.START, 2000, 'stand_toggle');
    this.prev = p.pressed;
    return { axes, actions };
  }
}
