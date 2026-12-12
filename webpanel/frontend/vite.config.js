import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  base: '/static/',
  plugins: [vue()],
  build: { outDir: '../static', emptyOutDir: true, license: { fileName: 'THIRD_PARTY_LICENSES.md' } },
})
