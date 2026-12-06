import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./styles.css";
import "./mission.css";
import "./theme.css";
import { themeScript } from "./theme";

export const metadata: Metadata = {
  title: "FORGE | Small models that forge their own tools",
  description: "An AI system that learns an application from its docs, forges its own tools and acts on the plant.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head><script dangerouslySetInnerHTML={{ __html: themeScript }} /></head>
      <body>{children}</body>
    </html>
  );
}
