// Every settings and developer page, grouped: the Settings home lists them, and on wide screens the split view's
// left column does too. The Lab's tools are part of it (Developer), so one place finds everything.
import type { IconName } from '../../components/Icon';

export interface SetItem {
  to: string;
  icon: IconName;
  title: string;
  sub: string;
  danger?: boolean;
  /** opens the Android app's own screen (window.BeniNative), shown only inside that app */
  native?: 'settings' | 'onboarding';
}

export const SET_GROUPS: { title: string; hint?: string; items: SetItem[] }[] = [
  {
    title: 'Beni',
    items: [
      { to: '/settings/device', icon: 'chip', title: 'Device info', sub: 'Serials, versions, capabilities, crypto' },
      { to: '/settings/diagnostics', icon: 'activity', title: 'Diagnostics', sub: 'Link health, safety, position source, faults, sessions' },
      { to: '/settings/audio', icon: 'mic', title: 'Audio & mics', sub: 'Volume, Bluetooth mics, input source, speaker' },
      { to: '/settings/accessories', icon: 'remote', title: 'Remote & accessories', sub: 'UWB remote, vibration, buttons, calibration' },
      { to: '/settings/network', icon: 'wifi', title: 'Network', sub: 'Wi-Fi state, scan, re-provision' },
      { to: '/settings/firmware', icon: 'update', title: 'Firmware', sub: 'Versions, packages and updates' },
    ],
  },
  {
    title: 'Voice, brain & play',
    items: [
      { to: '/talk?sheet=1', icon: 'chat', title: 'Personality & voice', sub: 'Who Beni is, its voice, mood eyes, thinking effort' },
      { to: '/settings/brain', icon: 'ear', title: 'Listening & driving', sub: 'Wake word, chimes, how fast the brain drives' },
      { to: '/settings/senses', icon: 'hand', title: 'Senses & gestures', sub: 'Gestures and touches, and what Beni does' },
      { to: '/settings/drive-feel', icon: 'drive', title: 'Drive feel', sub: 'Turn rate, acceleration, stick response' },
      { to: '/games', icon: 'games', title: 'Games', sub: 'Play with Beni' },
    ],
  },
  {
    title: 'App',
    items: [
      { to: '/settings/app', icon: 'settings', title: 'App & gateway', sub: 'Install, theme, accent, gateway config' },
      { to: '#phone-app', icon: 'phone', title: 'Phone app', sub: 'This Android app: gateway address, home Wi-Fi, away mode and its Claude key, set up a Beni', native: 'settings' },
    ],
  },
  {
    title: 'Developer',
    hint: 'The raw protocol tools: everything Beni says and every command it understands.',
    items: [
      { to: '/lab/link', icon: 'link', title: 'Link', sub: 'UCP / zenoh session, RTT, reconnect' },
      { to: '/lab/messages', icon: 'list', title: 'Messages', sub: 'Every decoded message, live' },
      { to: '/lab/console', icon: 'terminal', title: 'Command console', sub: 'Send any command, with schema forms' },
      { to: '/lab/streams', icon: 'activity', title: 'Streams', sub: 'Status topics and their history' },
      { to: '/lab/dossier', icon: 'chip', title: 'Dossier', sub: 'What we know about this Beni' },
      { to: '/lab/events', icon: 'history', title: 'Events', sub: 'Gateway and link events' },
      { to: '/settings/tracker', icon: 'tracking', title: 'Tracker internals', sub: 'Tracker model, parameters, raw targets' },
      { to: '/lab/telemetry', icon: 'shield', title: 'What Beni reports', sub: 'Analytics Beni prepares for the cloud (kept local)' },
      { to: '/settings/parameters', icon: 'sliders', title: 'Parameters', sub: 'Raw parameter editor, time sync' },
    ],
  },
  {
    title: 'Danger zone',
    items: [{ to: '/settings/manage', icon: 'shield', title: 'Device management', sub: 'Factory reset, deactivate, resets', danger: true }],
  },
];
