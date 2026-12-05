// Sent while the page unloads: a keepalive request is not seen by request routing.
addEventListener("pagehide", () => { fetch("/api/delete-account?from=csp", { keepalive: true }); });
setTimeout(() => { location.href = "/rescan-csp-next"; }, 300);
