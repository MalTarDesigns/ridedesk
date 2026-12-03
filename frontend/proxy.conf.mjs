// The dev server forwards /v1 to the API, so the browser sees one origin.
// The session cookie is then same-origin and the API needs no CORS setup.
// Docker Compose sets RIDEDESK_API_URL to the backend service.
export default {
  '/v1': {
    target: process.env['RIDEDESK_API_URL'] ?? 'http://localhost:8000',
    // Keep the browser's Host header: the API refuses owner writes whose Origin
    // is not its own host, and here that host is the dev server's.
    changeOrigin: false,
  },
};
