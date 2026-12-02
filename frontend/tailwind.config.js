/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        ink: { 950: "#05080f", 900: "#0a101c", 850: "#0d1524", 800: "#111b2e", 700: "#1a2740", 600: "#26375a" },
        accent: { DEFAULT: "#22d3ee", dim: "#0e7490" },
        long: "#22c55e",
        short: "#ef4444",
      },
      fontFamily: { sans: ["Inter", "system-ui", "sans-serif"], mono: ["JetBrains Mono", "ui-monospace", "monospace"] },
    },
  },
  plugins: [],
};
