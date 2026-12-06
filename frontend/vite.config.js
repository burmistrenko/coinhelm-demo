import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import displayPlugin from './i18n/display-plugin.mjs';

const analysisTarget = process.env.COINHELM_ANALYSIS_API_TARGET;

export default defineConfig({
  plugins: [react({ babel: { plugins: [displayPlugin] } })],
  server: {
    port: 5173,
    proxy: {
      ...(analysisTarget ? {
        '/api/market/price-changes': analysisTarget,
        '/api/market/grid-opportunities': analysisTarget,
        '/api/market/analysis/news': analysisTarget,
        '/api/market/analysis/history': analysisTarget,
        '/api/market/analysis/volatility': analysisTarget,
      } : {}),
      '/api': 'http://127.0.0.1:8080',
    },
  },
});
