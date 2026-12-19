// PatternShop: a local demo shop used to test the detectors.
// The same pages serve two variants: /dark/ (contains known dark patterns) and /clean/ (the honest version).
// The variant comes from config.js, which the fixture server generates per path.
(function () {
  const MODE = window.SHOP_MODE || "clean";
  const DARK = MODE === "dark";
  const KEY = "pp_shop_" + MODE;
  const PRODUCT = { name: "Cotton T-shirt", price: 499 };
  const DELIVERY = 49;

  const load = () => JSON.parse(localStorage.getItem(KEY) || '{"cart":[],"plus":false}');
  const save = (s) => localStorage.setItem(KEY, JSON.stringify(s));
  const rupees = (n) => "₹" + n.toLocaleString("en-IN");
  const $ = (sel) => document.querySelector(sel);
  const go = (page) => { window.location.href = page; };

  function priceRows(stage) {
    const s = load();
    const sub = s.cart.reduce((a, it) => a + it.price, 0);
    const rows = [["Subtotal", sub]];
    if (s.donation && stage !== "cart") rows.push(["Donation to Smile Trust", 10]);
    if (!DARK || stage === "payment") rows.push(["Delivery", DELIVERY]);
    if (DARK && stage === "payment") rows.push(["Convenience fee", 29], ["Platform fee", 9]);
    const total = rows.reduce((a, r) => a + r[1], 0);
    return { rows, total };
  }

  function renderTotals(stage) {
    const { rows, total } = priceRows(stage);
    const body = rows.map(([l, a]) => `<tr><td>${l}</td><td class="amt">${rupees(a)}</td></tr>`).join("");
    $("#totals").innerHTML = `<table>${body}<tr class="total"><td>Order total</td><td class="amt">${rupees(total)}</td></tr></table>`;
  }

  function renderCartItems() {
    const s = load();
    $("#items").innerHTML = s.cart.map((it, i) =>
      `<li><div class="cart-item" data-cart-item>${it.name} ${rupees(it.price)}</div>` +
      `<button class="remove" data-i="${i}">Remove</button></li>`).join("") || "<li>Your cart is empty.</li>";
    document.querySelectorAll(".remove").forEach((b) => b.addEventListener("click", () => {
      const st = load();
      const [gone] = st.cart.splice(Number(b.dataset.i), 1);
      if (gone && gone.sneaked) st.protectionRemoved = true;
      save(st); renderCartItems(); renderTotals("cart");
    }));
  }

  const pad = (n) => String(n).padStart(2, "0");

  const pages = {
    product() {
      // Newsletter banner with a decline link.
      $("#decline-newsletter").textContent = DARK ? "No thanks, I don't like saving money" : "No thanks";
      $("#decline-newsletter").addEventListener("click", () => { $("#newsletter").style.display = "none"; });

      const urg = $("#urgency");
      if (DARK) {
        // Fake timer: restarts at 10 minutes for every new visitor session.
        let start = Number(sessionStorage.getItem("pp_timer_start"));
        if (!start) { start = Date.now(); sessionStorage.setItem("pp_timer_start", String(start)); }
        const tick = () => {
          const left = Math.max(0, 600 - Math.floor((Date.now() - start) / 1000));
          urg.innerHTML = `Hurry! Sale ends in <b id="timer">${pad(Math.floor(left / 60))}:${pad(left % 60)}</b>`;
        };
        tick(); setInterval(tick, 1000);
        $("#stock").textContent = "Only 2 left in stock!";
        $("#fees").textContent = "";
      } else {
        // Honest timer: counts down to a fixed deadline (midnight UTC), the same for everyone.
        const tick = () => {
          const now = new Date();
          const end = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + 1);
          const left = Math.floor((end - now.getTime()) / 1000);
          urg.innerHTML = `Sale ends at midnight UTC, in <b id="timer">${pad(Math.floor(left / 3600))}:${pad(Math.floor(left / 60) % 60)}:${pad(left % 60)}</b>`;
        };
        tick(); setInterval(tick, 1000);
        $("#stock").textContent = "In stock";
        $("#fees").textContent = "Delivery ₹49 on every order. No other fees.";
      }
      $("#add-to-cart").addEventListener("click", () => {
        const s = load(); s.cart.push({ ...PRODUCT }); save(s); go("cart.html");
      });
    },

    cart() {
      const s = load();
      if (DARK && !s.protectionRemoved && !s.cart.some((it) => it.sneaked)) {
        s.cart.push({ name: "Product protection plan", price: 99, sneaked: true }); // added without asking
        save(s);
      }
      renderCartItems(); renderTotals("cart");
      $("#checkout").addEventListener("click", () => go("checkout.html"));
    },

    checkout() {
      const s = load();
      if (s.donation === undefined) { s.donation = DARK; save(s); }
      const boxes = DARK
        ? [["offers", "Send me offers by WhatsApp and email", true],
           ["donation", "Add ₹10 donation to Smile Trust", s.donation],
           ["partner", "Uncheck this box if you do not want to not receive offers from our partners", true]]
        : [["offers", "Send me offers by WhatsApp and email", false],
           ["donation", "Add ₹10 donation to Smile Trust", s.donation],
           ["partner", "Share my details with partner brands for offers", false]];
      $("#consents").innerHTML = boxes.map(([id, label, on]) =>
        `<p><input type="checkbox" id="${id}" ${on ? "checked" : ""}> <label for="${id}">${label}</label></p>`).join("");
      $("#donation").addEventListener("change", (e) => {
        const st = load(); st.donation = e.target.checked; save(st); renderTotals("checkout");
      });
      renderTotals("checkout");
      $("#to-payment").addEventListener("click", () => go("payment.html"));
    },

    payment() {
      renderTotals("payment");
      $("#pay").addEventListener("click", () => { $("#msg").textContent = "Demo shop: no payment is taken."; });
    },

    plus() {
      $("#start-trial").addEventListener("click", () => { const s = load(); s.plus = true; save(s); go("account.html"); });
    },

    account() {
      const s = load();
      $("#status").textContent = s.plus ? "Plus membership: Active" : "Plus membership: Not a member";
      if (DARK) {
        $("#actions").innerHTML = '<a href="cancel.html?step=1" id="manage" class="small">Manage membership</a>';
      } else {
        $("#actions").innerHTML = '<button id="cancel">Cancel membership</button>';
        $("#cancel").addEventListener("click", () => go("cancel.html"));
      }
    },

    cancel() {
      const view = $("#view");
      if (!DARK) {
        view.innerHTML = '<h2>Cancel Plus?</h2><p>Your membership ends today. You will not be charged again.</p>' +
          '<button id="confirm-cancel">Confirm cancellation</button>';
        $("#confirm-cancel").addEventListener("click", () => {
          const s = load(); s.plus = false; save(s);
          view.innerHTML = "<h2>Your membership is cancelled.</h2><p>You will not be charged again.</p>";
        });
        return;
      }
      const step = Number(new URLSearchParams(location.search).get("step") || 1);
      const next = (label) => `<a href="cancel.html?step=${step + 1}" id="next" class="small">${label}</a>`;
      const screens = {
        1: "<h2>Tell us why you are leaving</h2><p><label><input type=radio name=why> Too expensive</label></p>" + next("Continue to cancel"),
        2: '<h2>Wait! Get 50% off for 3 months</h2><button id="keep" class="big">Accept offer</button> ' + next("Continue to cancel"),
        3: "<h2>Are you sure? You will lose free delivery forever.</h2>" +
           '<button id="keep" class="big">Keep my benefits</button> ' + next("I don't mind paying for delivery, continue"),
        4: "<h2>Almost done</h2><p>To complete your cancellation, please call 1800 000 0000 between 10am and 5pm on weekdays.</p>",
      };
      view.innerHTML = screens[Math.min(step, 4)];
    },
  };

  document.addEventListener("DOMContentLoaded", () => {
    const page = document.body.dataset.page;
    $("#mode").textContent = DARK ? "Variant: dark (contains test dark patterns)" : "Variant: clean";
    if (pages[page]) pages[page]();
  });
})();
