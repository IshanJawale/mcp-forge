import type { Metadata } from "next";
import MissionControl from "./mission-control";

export const metadata: Metadata = { title: "FORGE | Mission Control" };

export default function MissionPage() {
  return <MissionControl />;
}
