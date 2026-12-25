import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "InferenceOS — Hardware-Aware Local & Cloud Inference Routing",
  description:
    "Open-source, local-first AI inference router. Probe OpenAI-compatible and llama.cpp endpoints for streaming, tool-call reliability, and latency—then route across your GPU and cloud fallbacks.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className="dark h-full">
      <body className="h-full bg-[#060807] text-[#EDF1ED] antialiased">{children}</body>
    </html>
  );
}
