// Runs in a dedicated Web Worker: its fetch is not made by the page's own script.
fetch("/api/worker-write", { method: "POST", body: "{}" }).catch(function () {});
