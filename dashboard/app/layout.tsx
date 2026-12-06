import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./styles.css";
import "./mission.css";

export const metadata: Metadata = {
  title: "FORGE | Mission Control",
  description: "An AI system that learns an application from its docs, forges its own tools and acts on the plant.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return <html lang="en"><body>{children}</body></html>;
}
