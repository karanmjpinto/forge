import type { Metadata } from "next";
import Link from "next/link";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";
import { Providers } from "./providers";
import { MainNav } from "@/components/nav";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "Forge",
  description: "AI-native software factory — turn intent into governed code.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
    >
      <body className="min-h-full bg-neutral-950 text-neutral-100 flex flex-col">
        <Providers>
          <header className="sticky top-0 z-20 border-b border-neutral-800 bg-neutral-900/95 backdrop-blur">
            <div className="mx-auto flex max-w-6xl items-center gap-4 px-4 py-3">
              <Link href="/" className="flex items-center gap-2 font-semibold">
                <span
                  aria-hidden
                  className="inline-flex h-7 w-7 items-center justify-center rounded bg-orange-500 font-mono text-sm font-bold text-white"
                >
                  F
                </span>
                <span className="text-lg tracking-tight">Forge</span>
              </Link>
              <span className="hidden text-xs text-neutral-500 sm:inline">
                AI-native software factory
              </span>
              <div className="ml-auto">
                <MainNav />
              </div>
            </div>
          </header>
          <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-8">
            {children}
          </main>
          <footer className="border-t border-neutral-800 px-4 py-3 text-center text-xs text-neutral-600">
            Forge — open-source AI-native software factory
          </footer>
        </Providers>
      </body>
    </html>
  );
}
