/** @type {import('tailwindcss').Config} */
module.exports = {
  darkMode: "class",
  content: [
    "./templates/**/*.html",
    "./apps/**/*.py",
  ],
  theme: {
    extend: {
      fontFamily: {
        sans: ['"Hanken Grotesk"', "ui-sans-serif", "system-ui", "sans-serif"],
        display: ['"Poppins"', '"Hanken Grotesk"', "ui-sans-serif", "system-ui", "sans-serif"],
      },
      colors: {
        app: "var(--bg)",
        surface: "var(--surface)",
        subtle: "var(--subtle)",
        line: "var(--border)",
        control: "var(--control)",
        ink: "var(--text)",
        ink2: "var(--text2)",
        mute: "var(--muted)",
        brand: "var(--primary)",
        "brand-hover": "var(--primary-hover)",
        "on-brand": "var(--on-primary)",
        accent: "var(--accent)",
        ok: "var(--success)",
        bad: "var(--danger)",
        warn: "var(--warning)",
        info: "var(--info)",
        sidebar: "var(--sidebar)",
        wa: "var(--wa)",
      },
    },
  },
  plugins: [],
};
