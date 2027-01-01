import type { Config } from 'tailwindcss';

const config: Config = {
  content: [
    './src/components/**/*.{js,ts,jsx,tsx,mdx}',
    './src/app/**/*.{js,ts,jsx,tsx,mdx}',
  ],
  theme: {
    colors: {
      transparent: 'transparent',
      current: 'currentColor',
      paper: 'var(--paper)',
      surface: 'var(--surface)',
      ink: {
        DEFAULT: 'var(--ink)',
        70: 'var(--ink-70)',
        55: 'var(--ink-55)',
      },
      rule: 'var(--rule)',
      accent: 'var(--accent)',
    },
    fontFamily: {
      sans: ['var(--font-sans)', 'system-ui', '-apple-system', 'sans-serif'],
      serif: ['var(--font-serif)', 'Georgia', 'serif'],
      mono: ['var(--font-mono)', 'ui-monospace', 'SFMono-Regular', 'monospace'],
    },
    fontWeight: {
      normal: '400',
      medium: '500',
    },
    fontSize: {
      display: [
        'var(--text-display)',
        {
          lineHeight: 'var(--leading-display)',
          letterSpacing: 'var(--tracking-display)',
          fontWeight: '500',
        },
      ],
      h1: [
        'var(--text-h1)',
        {
          lineHeight: 'var(--leading-h1)',
          letterSpacing: 'var(--tracking-h1)',
          fontWeight: '500',
        },
      ],
      h2: [
        'var(--text-h2)',
        {
          lineHeight: 'var(--leading-h2)',
          letterSpacing: 'var(--tracking-h2)',
          fontWeight: '500',
        },
      ],
      h3: [
        'var(--text-h3)',
        {
          lineHeight: 'var(--leading-h3)',
          letterSpacing: 'var(--tracking-h3)',
          fontWeight: '500',
        },
      ],
      'body-lg': [
        'var(--text-body-lg)',
        {
          lineHeight: 'var(--leading-body-lg)',
          letterSpacing: 'var(--tracking-body-lg)',
          fontWeight: '400',
        },
      ],
      body: [
        'var(--text-body)',
        {
          lineHeight: 'var(--leading-body)',
          letterSpacing: 'var(--tracking-body)',
          fontWeight: '400',
        },
      ],
      meta: [
        'var(--text-meta)',
        {
          lineHeight: 'var(--leading-meta)',
          letterSpacing: 'var(--tracking-meta)',
          fontWeight: '400',
        },
      ],
      micro: [
        'var(--text-micro)',
        {
          lineHeight: 'var(--leading-micro)',
          letterSpacing: 'var(--tracking-micro)',
          fontWeight: '500',
        },
      ],
    },
    spacing: {
      0: '0px',
      px: '1px',
      1: 'var(--space-1)',
      2: 'var(--space-2)',
      3: 'var(--space-3)',
      4: 'var(--space-4)',
      6: 'var(--space-6)',
      8: 'var(--space-8)',
      12: 'var(--space-12)',
      16: 'var(--space-16)',
      24: 'var(--space-24)',
      32: 'var(--space-32)',
      rail: 'var(--rail-height)',
      gutter: 'var(--grid-gutter)',
      page: 'var(--page-margin)',
    },
    maxWidth: {
      none: 'none',
      full: '100%',
      container: 'var(--grid-max-width)',
      prose: 'var(--measure-prose)',
    },
    borderRadius: {
      none: 'var(--radius-none)',
      control: 'var(--radius-control)',
    },
    boxShadow: {
      none: 'none',
      dialog: 'var(--shadow-dialog)',
    },
    backdropBlur: {
      none: '0px',
    },
    transitionDuration: {
      state: 'var(--dur-state)',
      move: 'var(--dur-move)',
      panel: 'var(--dur-panel)',
      narrative: 'var(--dur-narrative)',
    },
    transitionTimingFunction: {
      ui: 'var(--ease-ui)',
      narrative: 'var(--ease-narrative)',
    },
  },
  plugins: [],
};

export default config;
