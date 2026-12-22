import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Tomato AI — LLM Gateway Platform",
  description: "Enterprise LLM Gateway, Routing, Budgets, Guardrails, Observability & Refund Agent Console",
  icons: {
    icon: [{ url: "/icon.svg", type: "image/svg+xml" }],
    shortcut: "/icon.svg",
  },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className="dark">
      <body className="min-h-screen bg-navy-950 text-slate-200">{children}</body>
    </html>
  );
}
