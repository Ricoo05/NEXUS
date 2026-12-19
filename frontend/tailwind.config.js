/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      fontFamily: {
        mono: ['"JetBrains Mono"', '"Cascadia Code"', 'ui-monospace', 'SFMono-Regular', 'monospace'],
      },
      colors: {
        surface: {
          0: '#0b0d10',
          1: '#111419',
          2: '#171b22',
          border: '#232934',
        },
        claude: '#d97757',
        codex: '#10a37f',
        antigravity: '#4285f4',
      },
    },
  },
  plugins: [],
};
