import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, '.', '')
  // Dev proxy target; defaults to the Docker Compose backend service name
  const backendTarget = env.VITE_BACKEND_PROXY_TARGET || 'http://maestro_backend:8001'

  return {
    plugins: [react()],
    server: {
      proxy: {
        '/api/ws': {
          target: backendTarget.replace(/^http/, 'ws'),
          ws: true,
        },
        '/api': {
          target: backendTarget,
          changeOrigin: true,
        },
      },
    },
    define: {
      global: 'globalThis',
    },
    build: {
      rollupOptions: {
        output: {
          // Split heavy vendor groups so they are cached independently of app code
          manualChunks(id: string) {
            if (!id.includes('node_modules')) return undefined
            if (/node_modules\/(@tiptap|prosemirror-[^/]+|@remirror|orderedmap|rope-sequence|w3c-keyname|linkifyjs|tippy\.js)\//.test(id)) return 'vendor-tiptap'
            if (/node_modules\/(katex|rehype-katex|remark-math|micromark-extension-math|hast-util-from-html-isomorphic)\//.test(id)) return 'vendor-katex'
            if (/node_modules\/(easymde|react-simplemde-editor|codemirror|marked|typo-js|codemirror-spell-checker)\//.test(id)) return 'vendor-editor'
            if (/node_modules\/(react-markdown|remark-[^/]+|rehype-[^/]+|unified|micromark[^/]*|mdast-[^/]+|hast-[^/]+|unist-[^/]+|vfile[^/]*|property-information|space-separated-tokens|comma-separated-tokens|decode-named-character-reference|character-entities[^/]*|parse5|trim-lines|trough|bail|is-plain-obj|devlop|html-url-attributes|estree-util-[^/]+|zwitch|ccount|markdown-table|longest-streak|stringify-entities)\//.test(id)) return 'vendor-markdown'
            if (/node_modules\/(react|react-dom|react-router|react-router-dom|scheduler|zustand)\//.test(id)) return 'vendor-react'
            return undefined
          },
        },
      },
    },
  }
})
