import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";
import { TopNav } from "@/components/TopNav";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

const SITE_URL = process.env.NEXT_PUBLIC_SITE_URL || "http://localhost:3000";

export const metadata: Metadata = {
  metadataBase: new URL(SITE_URL),
  title: {
    default: "Hahlou — AI Voice Cloning Defense",
    template: "%s | Hahlou",
  },
  description:
    "Real-time AI-generated voice detection for Hindi, Tamil, and Telugu. Powered by MobileNetV2 and Log-Mel Spectrograms.",
  keywords: [
    "AI voice detection",
    "voice cloning",
    "deepfake audio",
    "Hahlou",
    "speech authentication",
    "Hindi Tamil Telugu",
  ],
  authors: [{ name: "Hahlou Team" }],
  robots: { index: true, follow: true },
  openGraph: {
    type: "website",
    url: SITE_URL,
    siteName: "Hahlou",
    title: "Hahlou — AI Voice Cloning Defense",
    description:
      "Real-time AI-generated voice detection. Upload audio to instantly detect cloned or synthetic voices.",
    images: [{ url: "/og-image.png", width: 1200, height: 630, alt: "Hahlou Dashboard" }],
  },
  twitter: {
    card: "summary_large_image",
    title: "Hahlou — AI Voice Cloning Defense",
    description: "Real-time AI-generated voice detection for South Asian languages.",
    images: ["/og-image.png"],
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  // UI copy is English; wrap non-Latin user snippets with element-level lang attributes.
  return (
    <html lang="en" className="dark">
      <body
        className={`${geistSans.variable} ${geistMono.variable} min-h-screen flex flex-col bg-[#090D16] text-slate-100 antialiased`}
      >
        <TopNav />
        <main className="flex-1 flex flex-col">{children}</main>
      </body>
    </html>
  );
}