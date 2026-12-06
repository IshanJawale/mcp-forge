import { Archivo, Inter, JetBrains_Mono } from "next/font/google";

/**
 * FORGE type: Archivo (variable width, condensed to expanded) for display, Inter for text, JetBrains Mono for labels.
 * Apply `forgeFonts` on a `.forge` root; it defines --f-font-display, --f-font-body and --f-font-mono there only,
 * so the FactorySim plant app keeps its own type.
 */
const display = Archivo({ subsets: ["latin"], axes: ["wdth"], variable: "--f-font-display", display: "swap" });
const body = Inter({ subsets: ["latin"], variable: "--f-font-body", display: "swap" });
const mono = JetBrains_Mono({ subsets: ["latin"], variable: "--f-font-mono", display: "swap" });

export const forgeFonts = `${display.variable} ${body.variable} ${mono.variable}`;
