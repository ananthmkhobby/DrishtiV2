import type { Metadata, Viewport } from "next";
import "./globals.css";
import { SplashGate } from "@/components/Splash";

export const metadata: Metadata = {
  title: "Drishti",
  description: "A calm guide that watches you work and helps you think.",
  manifest: "/manifest.json",
  appleWebApp: { capable: true, title: "Drishti", statusBarStyle: "default" },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  maximumScale: 1,
  themeColor: "#f7f4ec",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" className="h-full">
      <body className="h-full antialiased"><SplashGate>{children}</SplashGate></body>
    </html>
  );
}
