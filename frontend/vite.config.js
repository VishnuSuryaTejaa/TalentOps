import { createReadStream, readFileSync } from 'node:fs'
import { extname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// The interview room's speech detector (Silero VAD, @ricky0123/vad-web) fetches its model, its audio worklet
// and the onnxruntime WebAssembly at run time, from fixed names under one folder. They're copied from
// node_modules into /vad/ (served in dev, written into dist by the build), so nothing binary is committed.
const VAD_FILES = {
  'silero_vad_v5.onnx': '@ricky0123/vad-web/dist/silero_vad_v5.onnx',
  'vad.worklet.bundle.min.js': '@ricky0123/vad-web/dist/vad.worklet.bundle.min.js',
  'ort-wasm-simd-threaded.wasm': 'onnxruntime-web/dist/ort-wasm-simd-threaded.wasm',
  'ort-wasm-simd-threaded.mjs': 'onnxruntime-web/dist/ort-wasm-simd-threaded.mjs',
}
const VAD_TYPES = { '.onnx': 'application/octet-stream', '.js': 'text/javascript', '.mjs': 'text/javascript', '.wasm': 'application/wasm' }
const fromModules = (file) => fileURLToPath(new URL(`./node_modules/${file}`, import.meta.url))

function vadAssets() {
  return {
    name: 'talentops-vad-assets',
    configureServer(server) {
      server.middlewares.use('/vad', (req, res, next) => {
        const name = (req.url || '').split('?')[0].replace(/^\//, '')
        if (!Object.hasOwn(VAD_FILES, name)) return next()
        res.setHeader('Content-Type', VAD_TYPES[extname(name)])
        createReadStream(fromModules(VAD_FILES[name])).on('error', next).pipe(res)
      })
    },
    generateBundle() {
      for (const [name, file] of Object.entries(VAD_FILES)) {
        this.emitFile({ type: 'asset', fileName: `vad/${name}`, source: readFileSync(fromModules(file)) })
      }
    },
  }
}

export default defineConfig({
  plugins: [tailwindcss(), react(), vadAssets()],
  // The build's commit, attached to problem reports (src/lib/errorLog.js). Vercel sets the variable.
  define: { __APP_VERSION__: JSON.stringify((process.env.VERCEL_GIT_COMMIT_SHA || 'dev').slice(0, 7)) },
  server: {
    proxy: {
      '/api': {
        target: process.env.VITE_DEV_API_TARGET || 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
})
