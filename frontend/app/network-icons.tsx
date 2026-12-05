import type { ReactNode } from "react";

const glyphs: Record<string, ReactNode> = {
  network: (
    <>
      <circle cx="12" cy="5.5" r="3" />
      <circle cx="5" cy="18" r="3" />
      <circle cx="19" cy="18" r="3" />
      <path d="m10.5 8.2-4 7M13.5 8.2l4 7M8 18h8" />
    </>
  ),
  backbone: (
    <>
      <path d="M3 21h18M5 21V9l5-2v14m0-16 6-2v18m0-12 4 2v10M7 12v1m0 2v1m6-10v1m0 2v1m0 2v1m5 1v1" />
    </>
  ),
  medical_monitor: (
    <>
      <path d="M3.5 12a5 5 0 0 1 8.5-5 5 5 0 0 1 8.5 5L12 21l-5.2-5.7" />
      <path d="M2 13h5l2.4-4 3.3 7 2.1-4H20" />
    </>
  ),
  sensor: <path d="M2 12h5l3-7 4 15 3-9 2 3h3" />,
  care_console: (
    <>
      <rect x="2.5" y="4.5" width="19" height="13" rx="2" />
      <path d="M8 21h8m-4-3.5V21M5.5 11h3l1.5-3 2.5 5 1.3-2H18" />
    </>
  ),
  camera: (
    <>
      <path d="m3 8 13-3.5 4.5 5.5-12.8 4.2L3 10.8Zm12.4 4 3 1.5 2.4-1.2M8 14.1l1.4 3.4-2 2H3" />
    </>
  ),
  video_monitor: (
    <>
      <rect x="2.5" y="4.5" width="19" height="13.5" rx="2" />
      <path d="m10 8.3 4.7 2.9L10 14ZM8 21h8m-4-3v3" />
    </>
  ),
  security_console: (
    <>
      <path d="M12 2.5 20 6v6.7c0 4.7-4.4 7.4-8 9-3.6-1.6-8-4.3-8-9V6Z" />
      <path d="m8.5 12 2.3 2.4 4.7-5" />
    </>
  ),
  lock: (
    <>
      <rect x="4" y="10" width="16" height="11" rx="2" />
      <path d="M7.5 10V7a4.5 4.5 0 0 1 9 0v3m-4.5 5v2" />
    </>
  ),
  reader: (
    <>
      <rect x="3" y="5" width="18" height="14" rx="2" />
      <path d="M6 9h6m-6 3h3m5 3.5a5 5 0 0 0 0-7m2.5 8.5a7.7 7.7 0 0 0 0-10" />
    </>
  ),
  entry_control: (
    <>
      <path d="M3 21h18M6 21V4h11v17m-7-2V7l4-1v14Z" />
      <path d="M12.5 13h.1" />
    </>
  ),
  temp: (
    <>
      <path d="M9 14.3V5a3 3 0 0 1 6 0v9.3a5 5 0 1 1-6 0Z" />
      <circle cx="12" cy="18" r="1.3" />
      <path d="M12 17V9m6-3h2m-2 4h2" />
    </>
  ),
  air: (
    <>
      <path d="M3 9h11a3 3 0 1 0-2.8-4M2 13h16a2.8 2.8 0 1 0-1.8-5M4 17h8a2.5 2.5 0 1 1-2.4 3" />
    </>
  ),
  climate: (
    <>
      <circle cx="12" cy="12" r="2.1" />
      <path d="M10.2 10.3C6.7 5.5 10.4 2 13 3.6c2 1.1 0 4.5 0 6.2m1.1 1.1c4.9-3.4 8.1.2 6.8 2.7-1.2 2-4.6 0-6.6 0m-1.1 1.1c3.5 4.8-.2 8.2-2.8 6.5-1.8-1.2.2-4.5.1-6.2m-1.1-1c-4.7 3.4-8.2-.1-6.6-2.7 1.2-2 4.6.1 6.5 0" />
    </>
  ),
  light: (
    <>
      <path d="M8 14a6.1 6.1 0 1 1 8 0c-1 .9-1.2 2-1.2 3H9.2c0-1-.2-2-1.2-3ZM10 20h4m-3 2h2M2 8l1.5.5M21 8.5l1.1-.5M4.4 3.4l1 1M19.5 3.4l-1 1" />
    </>
  ),
  lighting: (
    <>
      <path d="M4 14h16l-4-8H8l-4 8Zm8 0v6m-4 1h8" />
    </>
  ),
  gateway: (
    <>
      <rect x="2.5" y="12" width="19" height="7" rx="2" />
      <path d="M6 12V4m12 8V5M5.5 15.6h3M12 15.6h.1m3 0h.1" />
    </>
  ),
  services: (
    <>
      <path d="m3 8 9-5 9 5-9 5Zm0 4.5 9 5 9-5M3 17l9 5 9-5" />
    </>
  ),
  warning: (
    <>
      <path d="m10.3 4-8 14a1.8 1.8 0 0 0 1.6 2.7h16.3a1.8 1.8 0 0 0 1.5-2.7l-8-14a2 2 0 0 0-3.4 0Z" />
      <path d="M12 9v5m0 2.7h.1" />
    </>
  ),
  devices: (
    <>
      <rect x="4" y="3" width="16" height="13" rx="2" />
      <path d="M8 21h8m-4-5v5m-7-9h14" />
    </>
  ),
  search: (
    <>
      <circle cx="10.5" cy="10.5" r="6.5" />
      <path d="m16 16 5 5" />
    </>
  ),
  expand: <path d="M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5" />,
  close: <path d="m6 6 12 12M18 6 6 18" />,
};

export function NetworkIcon({
  name,
  size = 22,
}: {
  name: string;
  size?: number;
}) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.55"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {glyphs[name === "standby" ? "gateway" : name] ?? glyphs.network}
    </svg>
  );
}
