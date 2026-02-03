import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./components/**/*.{js,ts,jsx,tsx,mdx}",
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        accent: {
          DEFAULT: "#002FA7", // Klein Blue
          hover: "#0024c2",
          light: "rgba(0, 47, 167, 0.08)",
        },
      },
    },
  },
  plugins: [],
};

export default config;
