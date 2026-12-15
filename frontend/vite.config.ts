import { defineConfig, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import fs from 'fs'
import path from 'path'
import zlib from 'zlib'

const GZIP_EXTS = new Set([
  '.js',
  '.css',
  '.html',
  '.json',
  '.svg',
  '.txt',
  '.xml',
  '.webmanifest',
  '.csv',
  '.ico',
  '.bmp',
  '.png',
  '.jpg',
  '.jpeg',
  '.webp',
]);

function collectDistFiles(dir: string, rootDir: string, acc: string[] = []): string[] {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const fullPath = path.join(dir, entry.name)
    if (entry.isDirectory()) {
      collectDistFiles(fullPath, rootDir, acc)
    } else if (entry.isFile()) {
      const rel = '/' + path.relative(rootDir, fullPath).replace(/\\/g, '/')
      if (rel === '/sw.js' || rel.endsWith('.map') || rel.endsWith('.gz')) continue
      acc.push(rel)
    }
  }
  return acc
}

function precompressDistAssets(outDir: string): number {
  let count = 0
  for (const rel of collectDistFiles(outDir, outDir)) {
    const ext = path.extname(rel).toLowerCase()
    if (!GZIP_EXTS.has(ext)) continue
    const fullPath = path.join(outDir, rel.replace(/^\//, ''))
    const raw = fs.readFileSync(fullPath)
    if (raw.length < 1024) continue
    const compressed = zlib.gzipSync(raw, { level: 9 })
    if (compressed.length < raw.length) {
      fs.writeFileSync(`${fullPath}.gz`, compressed)
      count++
    }
  }
  return count
}

function offlinePrecachePlugin(): Plugin {
  return {
    name: 'offline-precache-sw',
    apply: 'build',
    enforce: 'post',
    closeBundle() {
      const outDir = path.resolve(__dirname, 'dist')
      const swSourcePath = path.resolve(__dirname, 'public', 'sw.js')
      const swOutPath = path.join(outDir, 'sw.js')
      const sourceFile = fs.existsSync(swOutPath) ? swOutPath : swSourcePath
      if (!fs.existsSync(sourceFile)) return

      const urls = Array.from(new Set(['/', '/index.html', ...collectDistFiles(outDir, outDir)]))
      const buildVersion = `build-${Date.now()}`
      let swContent = fs.readFileSync(sourceFile, 'utf-8')
      swContent = swContent
        .replace(/\/\*__CACHE_VERSION__\*\/\s*'dev'/, JSON.stringify(buildVersion))
        .replace(/\/\*__PRECACHE_URLS__\*\/\s*\[\]/, JSON.stringify(urls))
      fs.writeFileSync(swOutPath, swContent, 'utf-8')
      const gzCount = precompressDistAssets(outDir)
      console.log(`[offline-precache-sw] Precached ${urls.length} assets and gzipped ${gzCount} assets in dist (${buildVersion})`)
    },
  }
}

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [react(), offlinePrecachePlugin()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  optimizeDeps: {
    include: ['jspdf', 'html2canvas'],
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'https://threepl-cj-capstone.onrender.com',
        changeOrigin: true,
        secure: true,
        rewrite: (path) => path
      }
    }
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    minify: 'terser',
    chunkSizeWarningLimit: 1000,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes('node_modules')) return;
          if (
            id.includes('node_modules/react-dom/') ||
            id.includes('node_modules\\react-dom\\') ||
            id.includes('node_modules/react/') ||
            id.includes('node_modules\\react\\') ||
            id.includes('node_modules/scheduler/') ||
            id.includes('node_modules\\scheduler\\') ||
            id.includes('react-router') ||
            id.includes('zustand') ||
            id.includes('@tanstack/react-query')
          ) return 'vendor_react';

          if (id.includes('phil-reg-prov-mun-brgy')) return 'vendor_ph_locations';
          if (id.includes('xlsx')) return 'vendor_xlsx';
          if (id.includes('recharts') || id.includes('d3-')) return 'vendor_charts';
          if (id.includes('leaflet') || id.includes('react-leaflet')) return 'vendor_leaflet';
          if (id.includes('jspdf') || id.includes('html2canvas')) return 'vendor_pdf';
          if (id.includes('lucide-react')) return 'vendor_icons';
          if (id.includes('framer-motion')) return 'vendor_motion';
          return undefined;
        }
      }
    }
  }
})

