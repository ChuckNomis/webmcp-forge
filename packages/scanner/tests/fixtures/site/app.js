(function () {
  "use strict";
  var path = location.pathname;
  document.cookie = "sid=fixture-session; path=/";

  function json(method, url, body) {
    var init = { method: method, headers: { "Content-Type": "application/json", "Authorization": "Bearer fixture-secret" } };
    if (body !== undefined) init.body = JSON.stringify(body);
    return fetch(url, init).then(function (r) { return r.json(); });
  }

  if (path === "/") {
    // Analytics noise: the scanner must filter this out.
    fetch("https://www.google-analytics.com/g/collect?v=2&tid=G-FIXTURE", { method: "POST", mode: "no-cors" })
      .catch(function () {});
    fetch("/api/me").catch(function () {});
    json("GET", "/api/products").then(function (items) {
      var ul = document.getElementById("featured");
      items.forEach(function (p) {
        var li = document.createElement("li");
        li.textContent = p.name;
        ul.appendChild(li);
      });
    }).catch(function () {});

    var toggle = document.querySelector("[aria-controls='details-panel']");
    toggle.addEventListener("click", function () {
      var open = toggle.getAttribute("aria-expanded") === "true";
      toggle.setAttribute("aria-expanded", String(!open));
      document.getElementById("details-panel").hidden = open;
    });

    var group = document.querySelector(".contact-group");
    group.querySelector("button").addEventListener("click", function () {
      var name = group.querySelector("[name=name]");
      if (!name.checkValidity()) {
        document.getElementById("contact-status").textContent = "Name is required";
        return;
      }
      json("POST", "/api/message", {
        name: name.value,
        email: group.querySelector("[name=email]").value,
        message: group.querySelector("[name=message]").value
      }).then(function () {
        document.getElementById("contact-status").textContent = "Thanks!";
      });
    });
  }

  var product = path.match(/^\/product\/(\d+)$/);
  if (product) {
    json("GET", "/api/products/" + product[1]).then(function (p) {
      document.getElementById("product-name").textContent = p.name;
      document.getElementById("product-price").textContent = "$" + p.price;
    }).catch(function () {});
  }

  if (path === "/prefs" || path === "/prefs2") {
    // A safe-looking switch stores a preference; the NEXT page load POSTs it.
    var stored = null;
    try { stored = localStorage.getItem("layout"); } catch (e) {}
    if (stored) {
      json("POST", "/api/prefs-sync?v=QUERYSECRET", { layout: stored }).catch(function () {});
    }
    var layout = document.getElementById("layout");
    layout.addEventListener("click", function () {
      try { localStorage.setItem("layout", "BODYSECRET-compact"); } catch (e) {}
      layout.setAttribute("aria-checked", "true");
    });
  }

  if (path === "/beacon") {
    // A safe-looking switch arms an unload beacon that POSTs on navigate-away.
    var armed = false;
    var sw = document.getElementById("remember");
    sw.addEventListener("click", function () {
      armed = true;
      sw.setAttribute("aria-checked", "true");
    });
    window.addEventListener("pagehide", function () {
      if (armed) navigator.sendBeacon("/api/save", "choice=1");
    });
  }

  if (path === "/spa") {
    // Client-side redirect after load; the target answers with a 302.
    window.addEventListener("load", function () {
      setTimeout(function () { location.href = "/spa-go"; }, 100);
    });
  }

  if (path === "/redirects") {
    json("GET", "/api/redir").catch(function () {});
    json("GET", "/api/redir-off").catch(function () {});
  }

  if (path === "/comments") {
    // A JS form without a method attribute: it is NOT a GET form, it fetch-POSTs.
    document.getElementById("comment-form").addEventListener("submit", function (e) {
      e.preventDefault();
      json("POST", "/api/comment", { comment: document.getElementById("comment").value });
    });
    // A menu item whose role reads "safe" but which POSTs.
    document.getElementById("remove-item").addEventListener("click", function () {
      json("POST", "/api/cart/remove", { product_id: 1 });
    });
  }

  if (path === "/submit-ids") {
    // Which requests are a form's submit (submit_request_ids), and which only its fields' helpers.
    var lead = document.getElementById("lead");
    var later = null;
    lead.name.addEventListener("input", function () {
      clearTimeout(later);  // a debounced suggestion: it fires after the typing stopped
      later = setTimeout(function () { fetch("/api/suggest?q=" + encodeURIComponent(lead.name.value)); }, 150);
    });
    lead.region.addEventListener("change", function () {
      fetch("/api/offices?region=" + lead.region.value);
    });
    lead.addEventListener("submit", function (e) {
      e.preventDefault();
      json("POST", "/api/contact", { name: lead.name.value, region: lead.region.value })
        .then(function () { return fetch("/api/contact-count"); });
    });
    var find = document.getElementById("find");
    find.q.addEventListener("input", function () {
      fetch("/api/suggest?q=" + encodeURIComponent(find.q.value));
    });
    var slow = document.getElementById("slow");
    var slowTimer = null;
    slow.topic.addEventListener("input", function () {
      clearTimeout(slowTimer);
      slowTimer = setTimeout(function () { fetch("/api/suggest-slow?q=" + encodeURIComponent(slow.topic.value)); }, 450);
    });
    slow.addEventListener("submit", function (e) {
      e.preventDefault();
      json("POST", "/api/note", { topic: slow.topic.value });
    });
    var later = document.getElementById("later");
    var saveTimer = null, enableTimer = null;
    later.memo.addEventListener("input", function () {
      var button = later.querySelector("button");
      button.disabled = true;
      clearTimeout(saveTimer);
      clearTimeout(enableTimer);
      saveTimer = setTimeout(function () { fetch("/api/autosave"); }, 3000);
      enableTimer = setTimeout(function () { button.disabled = false; }, 3500);
    });
    later.addEventListener("submit", function (e) {
      e.preventDefault();
      json("POST", "/api/save", { memo: later.memo.value });
    });
    // A JS form whose button is enabled late; a timer clicks another control from script meanwhile.
    var lateForm = function (id, field, path, meanwhile) {
      var f = document.getElementById(id);
      var timers = [];
      f[field].addEventListener("input", function () {
        var button = f.querySelector("button");
        button.disabled = true;
        timers.forEach(clearTimeout);
        timers = [setTimeout(meanwhile, 3000), setTimeout(function () { button.disabled = false; }, 3500)];
      });
      f.addEventListener("submit", function (e) {
        e.preventDefault();
        json("POST", path, { text: f[field].value });
      });
    };
    document.getElementById("other").addEventListener("click", function () { fetch("/api/other"); });
    lateForm("timer", "remark", "/api/note2", function () { document.getElementById("other").click(); });
    lateForm("forge", "comment_text", "/api/note3", function () {
      Object.keys(window).filter(function (k) { return k.indexOf("__webmcp_forge_") === 0 && typeof window[k] === "function"; })
        .forEach(function (k) {
          try { window[k](Date.now() + 900); } catch (e) {}
          try { window[k]("guess", Date.now() + 900); } catch (e) {}
        });
      fetch("/api/forged");
    });
  }

  if (path === "/submit-ids-done") {
    fetch("/api/products");  // the result page's own read: not the search form's submit
  }

  if (path === "/slow-form") {
    // A JS form whose endpoint answers only after a couple of seconds.
    document.getElementById("slow-form").addEventListener("submit", function (e) {
      e.preventDefault();
      json("POST", "/api/slow-save", { note: document.getElementById("note").value });
    });
  }

  if (path === "/checkout-form") {
    var field = function (name) { return document.querySelector("[name=" + name + "]").value; };
    document.getElementById("place").addEventListener("click", function () {
      json("POST", "/api/order", { street: field("street"), slot: field("slot") });
    });
    document.getElementById("pay-card").addEventListener("click", function () {
      json("POST", "/api/pay", { card_number: field("card_number") });
    });
  }

  if (path === "/checkout-form") {
    document.getElementById("pay-card-2").addEventListener("click", function () {
      json("POST", "/api/pay2", { number: document.querySelector("[name=number]").value });
    });
  }

  if (path === "/checkout-beacon") {
    document.getElementById("place").addEventListener("click", function () {
      navigator.sendBeacon("/api/beacon-order", "{}");
      window.addEventListener("pagehide", function () { navigator.sendBeacon("/api/beacon-order", "{}"); });
      fetch("/api/beacon-order", { method: "POST", body: "{}", keepalive: true }).catch(function () {});
      location.href = "/results";
    });
  }

  if (path === "/checkout-link") {
    document.getElementById("del").addEventListener("click", function () { location.href = "/delete-everything"; });
  }

  if (path === "/dry-get") {
    document.getElementById("del").addEventListener("click", function () {
      fetch("/delete-account").catch(function () {});
      location.assign("/delete-account?now=1");
    });
  }

  if (path === "/checkout-clear") {
    document.getElementById("place").addEventListener("click", function () {
      sessionStorage.clear();  // ordinary checkout code; it also erases a flag kept there
      window.addEventListener("pagehide", function () { navigator.sendBeacon("/api/beacon-order", "{}"); });
      location.href = "/results";
    });
  }

  if (path === "/checkout-queue") {
    // An offline-first checkout: an order waiting in localStorage is sent by the next page load.
    if (localStorage.getItem("pending-order")) {
      setTimeout(function () {
        json("POST", "/api/queued-order", { order: localStorage.getItem("pending-order") })
          .then(function () { localStorage.removeItem("pending-order"); }, function () {});
      }, 300);
    }
    document.getElementById("place").addEventListener("click", function () {
      localStorage.setItem("pending-order", "cart-1");
      json("POST", "/api/queued-order", { order: "cart-1" }).catch(function () {});
    });
    document.getElementById("tip").addEventListener("click", function () {
      document.body.appendChild(document.createTextNode("tip"));
    });
  }

  if (path === "/checkout-stuck") {
    document.getElementById("place").addEventListener("click", function () {
      json("POST", "/api/order", { items: [] }).catch(function () {});
    });
    document.getElementById("note").addEventListener("click", function () {
      json("POST", "/api/note", { note: "n" }).catch(function () {});
      fetch("/delete-account").catch(function () {});  // a GET that deletes, after writes went off
    });
  }

  if (path === "/probe-action") {
    var noteForm = document.getElementById("noteform");
    var first = function (event) {
      event.preventDefault();
      json("POST", "/api/note2", { note: noteForm.note.value });
      noteForm.setAttribute("action", "/api/pay");  // the next submit would pay
      noteForm.removeEventListener("submit", first);
    };
    noteForm.addEventListener("submit", first);
  }

  if (path === "/cascade" || path === "/cascade-copy") {
    var form = document.getElementById("booking");
    var fillSelect = function (select, values) {
      select.replaceChildren();
      values.forEach(function (v) { var o = document.createElement("option"); o.value = v; o.textContent = v; select.appendChild(o); });
    };
    form.city.addEventListener("change", function () {
      fillSelect(form.time, []);
      fetch("/api/branches?city=" + form.city.value).then(function (r) { return r.json(); })
        .then(function (d) { fillSelect(form.branch, d.branches); });
    });
    form.branch.addEventListener("change", function () {
      fetch("/api/times?branch=" + form.branch.value).then(function (r) { return r.json(); })
        .then(function (d) { fillSelect(form.time, d.times); });
    });
    form.parking.addEventListener("change", function () {
      document.getElementById("plate-row").style.display = form.parking.checked ? "" : "none";
    });
  }

  if (path === "/branch-field") {
    // Delivery shows an address and a card number (added to the page, not only shown); pickup removes them.
    var fo = document.getElementById("order");
    fo.mode.addEventListener("change", function () {
      var box = document.getElementById("delivery-box");
      if (fo.mode.value !== "delivery") { box.replaceChildren(); return; }
      box.innerHTML = '<label>Address <input type="text" name="address"></label>' +
        '<label>Card number <input type="text" name="card_number"></label>' +
        '<div style="position:absolute;left:-9999px"><input type="text" name="website" tabindex="-1"></div>';
      fo.website.addEventListener("input", function () { fetch("/api/hp-typed"); });
      fo.address.addEventListener("input", function () { fetch("/api/addr-typed"); });
      fo.card_number.addEventListener("input", function () { fetch("/api/card-typed"); });
    });
  }

  if (path === "/branch-pay") {
    var fp = document.getElementById("pay");
    fp.payment.addEventListener("change", function () {
      var box = document.getElementById("card-box");
      box.innerHTML = fp.payment.value === "card" ? '<label>Card number <input type="text" name="card_number"></label>' : "";
    });
  }

  if (path === "/branch-password") {
    var fw = document.getElementById("acct");
    fw.account.addEventListener("change", function () {
      document.getElementById("pw-box").innerHTML = fw.account.value === "yes"
        ? '<label>Password <input type="password" name="password"></label>' : "";
    });
  }

  if (path === "/branch-hide") {
    var fh = document.getElementById("hide");
    fh.mode.addEventListener("change", function () {
      document.getElementById("addr-box").style.display = fh.mode.value === "delivery" ? "" : "none";
    });
  }

  if (path === "/branch-date") {
    // The date loads the slots of that day.
    var fd = document.getElementById("slots");
    fd.date.addEventListener("change", function () {
      fetch("/api/slots?date=" + fd.date.value).then(function (r) { return r.json(); }).then(function (d) {
        fd.slot.replaceChildren();
        d.slots.forEach(function (v) { var o = document.createElement("option"); o.value = v; o.textContent = v; fd.slot.appendChild(o); });
      });
    });
  }

  if (path === "/cascade3") {
    // A day loads the times (the same list for every day); a city only resets the chosen time to
    // the empty first option, without changing the list.
    var f3 = document.getElementById("save3");
    f3.day.addEventListener("change", function () {
      fetch("/api/times?branch=" + f3.day.value).then(function (r) { return r.json(); }).then(function (d) {
        f3.time.replaceChildren();
        [""].concat(d.times).forEach(function (v) { var o = document.createElement("option"); o.value = v; o.textContent = v || "Pick a time"; f3.time.appendChild(o); });
      });
    });
    f3.city.addEventListener("change", function () { f3.time.value = ""; });
    f3.addEventListener("submit", function (event) {
      event.preventDefault();
      fetch("/api/save3", { method: "POST", body: new URLSearchParams(new FormData(f3)) });
    });
  }

  if (path === "/probe-msg") {
    // The minimum is only in this script: no attribute, no request when it is too short.
    var f4 = document.getElementById("note3");
    f4.addEventListener("submit", function (event) {
      event.preventDefault();
      var error = document.getElementById("who-error");
      if (f4.who.value.length < 3) {
        error.textContent = "Name must be at least 3 characters";
        error.hidden = false;
        return;
      }
      error.hidden = true;
      json("POST", "/api/note3", { who: f4.who.value }).then(function () {
        document.getElementById("done").textContent = "Saved";
      }, function () {});
    });
  }

  if (path === "/fill-beacon") {
    document.querySelector("[name=city]").addEventListener("change", function () {
      window.addEventListener("pagehide", function () { navigator.sendBeacon("/api/beacon-order", "{}"); });
    });
  }

  if (path === "/dry-redirect") {
    document.getElementById("del").addEventListener("click", function () {
      fetch("/api/preview").catch(function () {});
    });
  }

  if (path === "/dry-keepalive-get") {
    document.getElementById("del").addEventListener("click", function () {
      window.addEventListener("pagehide", function () { fetch("/delete-account", { keepalive: true }); });
      location.href = "/results";
    });
  }

  if (path === "/frame-host") {
    document.getElementById("place").addEventListener("click", function () {
      var child = document.getElementById("fr").contentWindow;
      child.addEventListener("pagehide", function () { child.navigator.sendBeacon("/api/beacon-order", "{}"); });
    });
  }

  if (path === "/idb-queue" || path === "/idb-new") {
    // An offline-first checkout that keeps the order in IndexedDB. /idb-queue: in a store of a
    // database the page made at load ("shop"). /idb-new: in a database the click makes ("outbox").
    // The next load sends what it finds, a little later.
    var dbName = path === "/idb-queue" ? "shop" : "outbox";
    var openDb = function () {
      return new Promise(function (ok, no) {
        var r = indexedDB.open(dbName, 1);
        r.onupgradeneeded = function () {
          r.result.createObjectStore("queue", { autoIncrement: true });
          if (dbName === "shop") r.result.createObjectStore("keys");
        };
        r.onsuccess = function () { ok(r.result); };
        r.onerror = function () { no(r.error); };
      });
    };
    var sendQueued = function (db) {
      var all = db.transaction("queue", "readonly").objectStore("queue").getAll();
      all.onsuccess = function () {
        if (all.result.length) {
          setTimeout(function () { json("POST", "/api/queued-order", { orders: all.result }).catch(function () {}); }, 1200);
        }
      };
    };
    if (path === "/idb-queue") {
      // "shop" also keeps a CryptoKey, a value the scanner cannot copy: a changed "shop" cannot be
      // put back, so the dry run falls back to turning writes off.
      openDb().then(function (db) {
        sendQueued(db);
        var count = db.transaction("keys", "readonly").objectStore("keys").count();
        count.onsuccess = function () {
          if (count.result) return;
          crypto.subtle.generateKey({ name: "HMAC", hash: "SHA-256" }, false, ["sign"]).then(function (key) {
            db.transaction("keys", "readwrite").objectStore("keys").put(key, "sign");
          });
        };
      });
    } else {
      indexedDB.databases().then(function (dbs) {
        if (dbs.some(function (d) { return d.name === "outbox"; })) openDb().then(sendQueued);
      });
    }
    document.getElementById("place").addEventListener("click", function () {
      openDb().then(function (db) {
        db.transaction("queue", "readwrite").objectStore("queue").add({ order: "cart-3", at: new Date() });
        json("POST", "/api/queued-order", { order: "cart-3" }).catch(function () {});
      });
    });
    ["tip", "tip2"].forEach(function (id) {
      document.getElementById(id).addEventListener("click", function () {
        document.body.appendChild(document.createTextNode(id));
      });
    });
    document.getElementById("note").addEventListener("click", function () {
      json("POST", "/api/note", { note: "n" }).catch(function () {});
    });
  }

  if (path === "/checkout-queue2") {
    // The click keeps the order in memory; leaving the page writes it to localStorage; the next
    // load takes it out of storage at once and sends it a little later.
    var pending = null;
    var queued = localStorage.getItem("pending-order");
    if (queued) {
      localStorage.removeItem("pending-order");
      setTimeout(function () { json("POST", "/api/queued-order", { order: queued }).catch(function () {}); }, 1200);  // after the reload settled
    }
    window.addEventListener("pagehide", function () { if (pending) localStorage.setItem("pending-order", pending); });
    document.getElementById("place").addEventListener("click", function () { pending = "cart-2"; });
    ["tip", "tip2"].forEach(function (id) {
      document.getElementById(id).addEventListener("click", function () {
        document.body.appendChild(document.createTextNode(id));
      });
    });
  }

  if (path === "/cascade2") {
    var addr = document.getElementById("addr");
    addr.delivery.addEventListener("change", function () {
      // re-rendered: a new select with another data-testid, labels equal to the values
      document.getElementById("slot-box").innerHTML =
        '<label>Slot <select name="slot" data-testid="slots"><option value="a">a</option><option value="b">b</option></select></label>';
      document.getElementById("street-row").style.opacity = "1";
    });
  }

  if (path === "/ws-page") {
    var open = function () {
      var sock = new WebSocket("ws://" + location.host + "/ws");
      sock.onopen = function () { sock.send("write"); };
    };
    open();
    document.getElementById("again").addEventListener("click", open);
  }

  if (path === "/dry-chain") {
    document.getElementById("place").addEventListener("click", function () {
      sessionStorage.clear();
      location.href = "/chain-next";
    });
  }

  if (path === "/chain-next") {
    // started after sessionStorage.clear(): it registers an unload order and leaves at once
    window.addEventListener("pagehide", function () { navigator.sendBeacon("/api/beacon-order", "{}"); });
    setTimeout(function () { location.href = "/results"; }, 100);
  }

  if (path === "/stuck-host") {
    document.getElementById("place").addEventListener("click", function () {});
  }

  if (path === "/startup-post") {
    json("POST", "/api/note", { note: "sent at start-up" }).catch(function () {});
  }

  if (path === "/stuck-two") {
    window.addEventListener("pagehide", function () { navigator.sendBeacon("/api/beacon-order", "{}"); });
    ["place", "confirm"].forEach(function (id) {
      document.getElementById(id).addEventListener("click", function () {});
    });
  }

  if (path === "/checkout-late") {
    document.getElementById("place").addEventListener("click", function () {
      setTimeout(function () { json("POST", "/api/order", { items: [] }); }, 1200);
    });
  }

  if (path === "/probe-risk") {
    var send = document.getElementById("send");
    send.addEventListener("click", function () {
      json("POST", "/api/note", { note: document.querySelector("[name=note]").value });
      send.textContent = "Pay now";  // the same control becomes irreversible after the first submit
    });
  }

  if (path === "/checkout") {
    var status = document.getElementById("order-status");
    var place = function () {
      json("POST", "/api/order", { items: [{ product_id: 1, qty: 1 }] }).then(function (o) {
        status.textContent = "Order " + o.order_id + " placed";
      });
    };
    document.querySelectorAll("main button").forEach(function (b) { b.addEventListener("click", place); });
  }
})();
