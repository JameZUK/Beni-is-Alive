// go2rtc live video (deploy/go2rtc.yaml): WebRTC with Beni's native HEVC where the browser can decode it
// (Safari / iPad), an H.264 transcode otherwise (Android Firefox), then MSE, then MJPEG. The player class
// comes from go2rtc itself (/go2rtc/video-rtc.js, forwarded by nginx behind the login).

export function go2rtcWsUrl(loc: { protocol: string; host: string } = globalThis.location): string {
  return `${loc.protocol === 'https:' ? 'wss:' : 'ws:'}//${loc.host}/go2rtc/api/ws?src=beni`;
}

let loading: Promise<boolean> | null = null;

/** Define <beni-rtc> from go2rtc's VideoRTC once. Resolves false if go2rtc is unreachable. */
export function loadGo2rtc(): Promise<boolean> {
  if (!loading) {
    loading = (async () => {
      try {
        const url = `${globalThis.location.origin}/go2rtc/video-rtc.js`;
        const mod = (await import(/* @vite-ignore */ url)) as { VideoRTC: CustomElementConstructor };
        if (!customElements.get('beni-rtc')) {
          const Base = mod.VideoRTC as unknown as { new (): HTMLElement & { video: HTMLVideoElement; oninit(): void } };
          class BeniRtc extends Base {
            oninit() {
              super.oninit();
              this.video.controls = false;
              this.video.muted = true; // Beni's video has no audio track; muted also allows autoplay
              this.style.display = 'block';
              this.style.width = '100%';
              this.style.height = '100%';
            }
          }
          customElements.define('beni-rtc', BeniRtc as unknown as CustomElementConstructor);
        }
        return true;
      } catch {
        loading = null; // allow a retry later
        return false;
      }
    })();
  }
  return loading;
}

export type RtcElement = HTMLElement & {
  mode: string;
  media: string;
  src: string;
  video?: HTMLVideoElement;
  pc?: RTCPeerConnection | null;
};
