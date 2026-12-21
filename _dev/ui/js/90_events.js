// VOLT 4 lead glue: SSE kinds added in v4 ('oc', 'overlay', 'session') are forwarded to the page that owns them.
window.__voltEvent = function (kind, data) {
  if (kind === 'oc' && typeof window.VoltOcEvent === 'function') window.VoltOcEvent(data);
  else if (kind === 'overlay' && typeof window.VoltOverlayEvent === 'function') window.VoltOverlayEvent(data);
  else if (kind === 'session' && typeof window.VoltSessionEvent === 'function') window.VoltSessionEvent(data);
};
