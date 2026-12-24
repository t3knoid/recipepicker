// Client-side features that work identically on the FastAPI site and the static site:
// 1) serving scaler on recipe pages, 2) search over api/v1/search-index.json.
// Plus, in the hosted editor only: 3) saving drafts to GitHub in the background.
(function () {
  const BASE = document.body.dataset.base || "/";

  // ---------- number formatting (mirrors recipebox/scaling.py:format_number) ----------
  const NICE = [
    [1 / 2, "½"], [1 / 3, "⅓"], [2 / 3, "⅔"], [1 / 4, "¼"], [3 / 4, "¾"],
    [1 / 6, "⅙"], [5 / 6, "⅚"], [1 / 8, "⅛"], [3 / 8, "⅜"], [5 / 8, "⅝"], [7 / 8, "⅞"],
  ];
  function fmt(x) {
    if (x <= 0) return "0";
    const whole = Math.floor(x + 1e-9);
    const frac = x - whole;
    if (frac < 0.04) return String(whole);
    if (frac > 0.96) return String(whole + 1);
    let best = NICE[0];
    for (const n of NICE) if (Math.abs(n[0] - frac) < Math.abs(best[0] - frac)) best = n;
    if (Math.abs(best[0] - frac) < 0.02) return whole ? whole + best[1] : best[1];
    const d = x < 10 ? 2 : 1;
    return String(parseFloat(x.toFixed(d)));
  }

  // ---------- scaler ----------
  const scaler = document.querySelector(".scaler");
  if (scaler) {
    const base = parseFloat(scaler.dataset.base) || null;
    const input = scaler.querySelector("input.servings");
    const reset = scaler.querySelector(".reset");
    const qtys = document.querySelectorAll(".ingredients .qty");

    function apply(factor) {
      qtys.forEach((el) => {
        const q = parseFloat(el.dataset.q) * factor;
        const hi = el.dataset.hi ? "–" + fmt(parseFloat(el.dataset.hi) * factor) : "";
        el.textContent = fmt(q) + hi;
        el.classList.toggle("scaled", factor !== 1);
      });
      reset.hidden = factor === 1;
      scaler.querySelectorAll("[data-factor]").forEach((b) =>
        b.classList.toggle("on", parseFloat(b.dataset.factor) === factor));
      const url = new URL(location.href);
      if (factor === 1) { url.searchParams.delete("servings"); url.searchParams.delete("scale"); }
      else if (base) url.searchParams.set("servings", +(base * factor).toFixed(2));
      else url.searchParams.set("scale", factor);
      history.replaceState(null, "", url);
    }

    if (base && input) {
      const setServings = (n) => { if (n > 0) { input.value = +n.toFixed(2); apply(n / base); } };
      input.addEventListener("input", () => setServings(parseFloat(input.value)));
      scaler.querySelectorAll("[data-step]").forEach((b) =>
        b.addEventListener("click", () => setServings(Math.max(1, (parseFloat(input.value) || base) + +b.dataset.step))));
      reset.addEventListener("click", () => setServings(base));
      const p = parseFloat(new URLSearchParams(location.search).get("servings"));
      if (p) setServings(p);
    } else {
      scaler.querySelectorAll("[data-factor]").forEach((b) =>
        b.addEventListener("click", () => apply(parseFloat(b.dataset.factor))));
      reset.addEventListener("click", () => apply(1));
      const s = parseFloat(new URLSearchParams(location.search).get("scale"));
      if (s) apply(s);
    }
  }

  // ---------- search (mirrors recipebox/search.py) ----------
  const results = document.getElementById("search-results");
  if (!results) return;
  const status = document.getElementById("search-status");
  const qInput = document.getElementById("q");
  const urlQ = new URLSearchParams(location.search).get("q");
  if (urlQ && !qInput.value) qInput.value = urlQ; // static pages can't pre-render ?q=
  const W = { title: 8, tags: 5, ingredients: 3, text: 1 };
  const tokenize = (s) =>
    (s || "").normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase().match(/[a-z0-9]+/g) || [];
  let docs = null;

  function score(d, terms) {
    let total = 0;
    for (const term of terms) {
      let best = 0;
      for (const f of Object.keys(W)) {
        const toks = d._t[f];
        if (toks.includes(term)) best = Math.max(best, W[f]);
        else if (toks.some((t) => t.startsWith(term))) best = Math.max(best, W[f] * 0.6);
      }
      if (!best) return 0;
      total += best;
    }
    return total;
  }
  const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

  function run() {
    const q = qInput.value.trim();
    const terms = tokenize(q);
    if (!terms.length) { results.innerHTML = ""; status.textContent = ""; return; }
    const hits = docs.map((d) => [score(d, terms), d]).filter((h) => h[0] > 0)
      .sort((a, b) => b[0] - a[0] || a[1].title.localeCompare(b[1].title));
    status.textContent = hits.length + (hits.length === 1 ? " recipe" : " recipes");
    results.innerHTML = hits.map(([, d]) =>
      `<li class="card"><a href="${BASE}recipes/${d.slug}/">${esc(d.title)}</a>` +
      `<div class="cardtags">${d.tags.slice(0, 4).map((t) => `<span>${esc(t)}</span>`).join("")}</div></li>`).join("");
    const url = new URL(location.href); url.searchParams.set("q", q); history.replaceState(null, "", url);
  }

  fetch(BASE + "api/v1/search-index.json")
    .then((r) => r.json())
    .then((data) => {
      docs = data.map((d) => ({ ...d, _t: {
        title: tokenize(d.title), tags: tokenize(d.tags.join(" ")),
        ingredients: tokenize(d.ingredients), text: tokenize(d.text) } }));
      run();
      let t; qInput.addEventListener("input", () => { clearTimeout(t); t = setTimeout(run, 120); });
    })
    .catch(() => (status.textContent = "Couldn't load the search index."));
})();

// ---------- hosted editor: save unsaved edits as a draft on GitHub ----------
// The server marks the page when edits are only on this server. A few seconds later, or at once
// if the page is left first, the page asks the server to commit them to the drafts branch. The
// commit runs inside that request, so a serverless host keeps the instance alive until it's done.
(function () {
  const el = document.querySelector("[data-draft-status]");
  if (!el) return;
  const url = el.dataset.saveUrl;
  let state = +el.dataset.unsaved > 0 ? "unsaved" : "idle";
  let timer = null;

  function show(next, text, title) {
    state = next;
    el.className = "draft-status small " + next;
    el.textContent = text;
    el.title = title || "";
    if (next === "failed") {
      const retry = document.createElement("button");
      retry.type = "button";
      retry.className = "linklike small";
      retry.textContent = "Retry";
      retry.addEventListener("click", save);
      el.append(retry);
    }
  }

  function save() {
    clearTimeout(timer);
    show("saving", "Saving draft…");
    fetch(url, { method: "POST", credentials: "same-origin", headers: { Accept: "application/json" } })
      .then((r) => r.json().catch(() => ({})).then((d) => ({ ok: r.ok, d })))
      .then(({ ok, d }) => {
        if (!ok) throw new Error(d.error || "The server didn't save the draft.");
        show("saved", "Draft saved", "Saved to the drafts branch on GitHub. Publish to put it on the site.");
      })
      .catch((e) => show("failed", "Draft not saved", e.message));
  }

  if (state === "unsaved") {
    show("unsaved", "Unsaved: only on this server", "Your latest edits are saved as a draft on GitHub in a moment.");
    timer = setTimeout(save, 3000);
  }
  // Leaving before the timer fires: send the save anyway. A beacon outlives the page.
  window.addEventListener("pagehide", () => {
    if (state === "unsaved" && navigator.sendBeacon) {
      clearTimeout(timer);
      navigator.sendBeacon(url);
    }
  });
  window.addEventListener("beforeunload", (e) => {
    if (state === "failed" || state === "saving") {
      e.preventDefault();
      e.returnValue = "";
    }
  });
})();
