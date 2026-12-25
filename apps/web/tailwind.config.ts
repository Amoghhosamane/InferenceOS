import type { Config } from "tailwindcss";

export default {
  darkMode: "class",
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        canvas: "#060807",
        surface: "#0D120E",
        elevated: "#141C16",
        "border-subtle": "#1E2A21",
        "border-strong": "#2E3E31",
        "green-dark": "#143322",
        "green-primary": "#1F5436",
        "green-hover": "#296B46",
        "olive-muted": "#4E5A36",
        "olive-accent": "#849456",
        "olive-bright": "#A3B372",
        "ink-primary": "#EDF1ED",
        "ink-secondary": "#9CA89E",
        "ink-muted": "#637065",
        "status-pass": "#4E9A68",
        "status-fail": "#B85C4F",
      },
      fontFamily: {
        sans: ["Inter", "Geist", "-apple-system", "BlinkMacSystemFont", "Segoe UI", "sans-serif"],
        mono: ["JetBrains Mono", "Geist Mono", "ui-monospace", "SFMono-Regular", "Menlo", "monospace"],
      },
    },
  },
  plugins: [],
} satisfies Config;
