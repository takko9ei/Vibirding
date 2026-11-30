import react from '@vitejs/plugin-react'
import { createLogger, defineConfig, loadEnv, type ProxyOptions } from 'vite'
import { isRequestId, requestIdHeader } from './src/api/requestId.ts'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, '.', '')
  const apiTarget = env.VITE_API_TARGET || 'http://127.0.0.1:8000'
  const logger = createLogger()
  const error = logger.error.bind(logger)
  logger.error = (message, options) => {
    // Vite's default HTTP proxy error includes the original URL and stack.
    if (!message.includes('http proxy error:')) error(message, options)
  }
  const proxy: ProxyOptions = {
    target: apiTarget,
    changeOrigin: true,
    configure(server) {
      server.on('error', (_error, request, response) => {
        const id = request.headers[requestIdHeader.toLowerCase()]
        const requestField = isRequestId(id) ? ` request_id=${id}` : ''
        error(`stage=proxy category=web status=failed http_status=502${requestField}`)
        if (isRequestId(id) && 'setHeader' in response && !response.headersSent) {
          response.setHeader(requestIdHeader, id)
        }
      })
    },
  }

  return {
    customLogger: logger,
    plugins: [react()],
    server: {
      host: '127.0.0.1',
      port: 5173,
      strictPort: true,
      proxy: {
        '/api': proxy,
        '/media': proxy,
      },
    },
    preview: {
      host: '127.0.0.1',
      port: 4173,
      strictPort: true,
    },
  }
})
