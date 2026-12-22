import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Tomato AI Platform — The LLM Gateway 40 Teams Ship On",
  description: "Enterprise LLM Gateway, Routing, Budgets, Guardrails, Observability & Refund Agent Console",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className="dark">
      <body className="min-h-screen bg-navy-950 text-slate-200">{children}</body>
    </html>
  );
}
