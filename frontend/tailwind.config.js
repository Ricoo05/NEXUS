/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      fontFamily: {
        sans: ['Inter', '"Segoe UI Variable Display"', '"Segoe UI"', 'system-ui', '-apple-system', 'sans-serif'],
        mono: ['"JetBrains Mono"', '"Cascadia Code"', 'Consolas', 'ui-monospace', 'SFMono-Regular', 'monospace'],
      },
      colors: {
        // Obsidian Tactical HUD surfaces. `border` is rgba(255,255,255,0.08) flattened over the panel colour
        // so Tailwind opacity modifiers (`border-surface-border/50`) keep working.
        surface: {
          0: '#07090D',
          1: '#0D1119',
          2: '#131925',
          border: '#20242B',
        },
        // NEXUS theme tokens: one place (index.css :root) defines the palette.
        nx: {
          base: 'var(--nx-base)',
          sunk: 'var(--nx-sunk)',
          panel: 'var(--nx-panel)',
          raised: 'var(--nx-raised)',
          hi: 'var(--nx-hi)',
          hover: 'var(--nx-hover)',
          line: 'var(--nx-line)',
          line2: 'var(--nx-line2)',
          line3: 'var(--nx-line3)',
        },
        // Provider signature accents.
        claude: '#E08A5E',
        antigravity: '#38BDF8',
        codex: '#34D399',
      },
      keyframes: {
        indeterminate: {
          '0%': { transform: 'translateX(-100%)' },
          '100%': { transform: 'translateX(250%)' },
        },
        breathe: {
          '0%, 100%': { opacity: '0.35' },
          '50%': { opacity: '0.9' },
        },
      },
      animation: {
        indeterminate: 'indeterminate 1.8s ease-in-out infinite',
        breathe: 'breathe 2.2s ease-in-out infinite',
      },
    },
  },
  plugins: [],
};
