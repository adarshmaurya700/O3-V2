import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./style.css";
import "@xyflow/react/dist/style.css";

export const metadata: Metadata = {
  title: "O3 · Campus Operations",
  description: "Team IRIS synthetic IoT operations center",
  icons: { icon: { url: "/o3-logo.png", type: "image/png" } },
};
export default function Layout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
