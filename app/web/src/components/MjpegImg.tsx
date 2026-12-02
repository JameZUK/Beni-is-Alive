// An <img> showing a multipart MJPEG stream (/api/video.mjpg). Chromium keeps downloading such a stream after React
// removes the element: live 2026-11-23 the gateway still counted the viewer, and kept decoding for it, long after
// Drive had switched to the hardware decoder. Clearing src on the way out ends the download. (Changing src already
// cancels the old one.)
import { useEffect, useRef, type ImgHTMLAttributes } from 'react';

export function MjpegImg(props: ImgHTMLAttributes<HTMLImageElement>) {
  const ref = useRef<HTMLImageElement>(null);
  useEffect(() => {
    const el = ref.current;
    return () => {
      if (el) el.src = 'data:,';
    };
  }, []);
  return <img ref={ref} {...props} />;
}
