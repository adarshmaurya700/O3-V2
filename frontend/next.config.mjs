import { PHASE_DEVELOPMENT_SERVER } from "next/constants.js";

export default function configure(phase) {
  const common = { devIndicators: false, experimental: { cpus: 1 } };
  if (phase === PHASE_DEVELOPMENT_SERVER) {
    return {
      ...common,
      async rewrites() {
        return [
          {
            source: "/api/:path*",
            destination: "http://127.0.0.1:8027/api/:path*",
          },
        ];
      },
    };
  }
  return { ...common, output: "export", trailingSlash: true };
}
