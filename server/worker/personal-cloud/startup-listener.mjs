import http from 'node:http';

// Let Kubernetes establish the Service route during native bootstrap. Only the
// manager's authenticated readiness request may wait. User traffic cannot run.
export function startListener(authorized, port = 3084, host = '0.0.0.0') {
  const waiting = new Set();
  let dispatch;
  const unavailable = res => {
    res.writeHead(503, {'Cache-Control': 'no-store', Connection: 'close'});
    res.end();
  };
  const server = http.createServer((req, res) => {
    if (dispatch) return dispatch(req, res);
    if (req.method !== 'GET' || req.url !== '/__cloud/ready' ||
        !authorized(req) || waiting.size >= 4) return unavailable(res);
    const finish = () => {
      clearTimeout(timer);
      waiting.delete(proceed);
      res.off('close', finish);
    };
    const proceed = () => {
      finish();
      if (!res.destroyed) dispatch(req, res);
    };
    const timer = setTimeout(() => { finish(); unavailable(res); }, 3500);
    res.once('close', finish);
    waiting.add(proceed);
  });
  // Until native activation there is no Upgrade handler. Node closes upgrades.
  server.listen(port, host);
  return {server, activate(handler) {
    if (dispatch) throw new Error('STARTUP_ALREADY_ACTIVATED');
    dispatch = handler;
    for (const proceed of waiting) proceed();
  }};
}
