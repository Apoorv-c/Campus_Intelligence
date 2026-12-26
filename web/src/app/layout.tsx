import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Campus Intelligence",
  description: "One student record that admissions, timetable, fees, faculty and placement can all trust.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="min-h-full flex flex-col bg-slate-50 text-slate-900">{children}</body>
    </html>
  );
}
