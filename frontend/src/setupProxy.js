const { createProxyMiddleware } = require('http-proxy-middleware');

// `npm start` only: the API and the two files Flask serves come from the running backend.
// pathFilter, not app.use('/api', ...): http-proxy-middleware 3 drops a mount path, so /api/x arrived as /x.
module.exports = function(app) {
  app.use(
    createProxyMiddleware({
      target: 'http://127.0.0.1:5001',
      pathFilter: ['/api', '/manifest.json', '/favicon.ico'],
      changeOrigin: true,
      timeout: 30000,
    })
  );
};
