"use strict";
const $ = (id) => document.getElementById(id);

/** Build an element. Text always goes in as text, never as HTML: names come from other sites. */
function el(tag, props = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  node.append(...kids.flat().filter((x) => x !== null && x !== undefined && x !== false));
  return node;
}

const inr = new Intl.NumberFormat("en-IN");
const exact = (n) => "₹" + inr.format(n);
const rounded = (n) => "₹" + inr.format(Math.round(n / 100) * 100);
const priceText = (n) => (n ? rounded(n) : "Price not confirmed");
const NC = "Not confirmed";

const day = (iso) => new Date(iso.length === 10 ? iso + "T00:00:00+05:30" : iso)
  .toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "Asia/Kolkata" });
const when = (iso) => (iso.length === 10 ? day(iso) : new Date(iso).toLocaleString("en-IN",
  { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZone: "Asia/Kolkata" }));

const SPECS = {
  antutu: ["AnTuTu score", "int"], processor: ["Processor", "text"], ram_gb: ["RAM (GB)", "int"],
  ram_type: ["RAM type", ["LPDDR4X", "LPDDR5", "LPDDR5X"]], storage_gb: ["Storage (GB)", "int"],
  storage_type: ["Storage type", ["UFS 2.2", "UFS 3.1", "UFS 4.0", "UFS 4.1"]], battery_mah: ["Battery (mAh)", "int"],
  battery_type: ["Battery type", ["Lithium-ion", "Silicon-carbon"]], charging_w: ["Charging (W)", "int"],
  display_type: ["Display type", ["AMOLED", "LCD"]], display_shape: ["Display shape", ["Flat", "Curved"]],
  main_sensor: ["Main camera sensor", "text"], ois: ["Main camera OIS", "bool"], android: ["Android version", "int"],
  os_updates: ["OS updates (years)", "int"], ip: ["IP rating", "text"], wifi: ["Wi-Fi", "int"], bluetooth: ["Bluetooth", "text"],
  glass: ["Screen glass", "text"], body: ["Body toughness", ["None", "MIL-STD-810G", "MIL-STD-810H"]],
  front_sensor: ["Front camera sensor", "text"], nfc: ["NFC", "bool"], front_af: ["Front camera autofocus", "bool"],
};
const UNITS = { ram_gb: " GB", storage_gb: " GB", battery_mah: " mAh", charging_w: " W", os_updates: " years" };
function show(key, v) {
  if (v === null || v === undefined) return NC;
  if (key === "price") return exact(v);
  if (key === "stock") return v ? "In stock" : "Out of stock";
  if (typeof v === "boolean") return v ? "Yes" : "No";
  if (key === "wifi") return "Wi-Fi " + v;
  if (typeof v === "number") return (key === "android" ? v : inr.format(v)) + (UNITS[key] || "");
  return v;
}

let S = null;
let tab = "buy";
let picks = null;

async function api(path, data) {
  let res;
  try {
    res = await fetch("/api/" + path, data === undefined ? {} : {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
  } catch { throw new Error("Phone Checker is not running. Start it again in Termux."); }
  const out = await res.json();
  if (!res.ok) throw new Error(out.error);
  return out;
}
let toastTimer;
function toast(text) {
  const box = $("toast");
  box.textContent = text;
  // Showing it again as a popover lifts it above an open details window.
  if (box.matches(":popover-open")) box.hidePopover();
  box.showPopover();
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.hidePopover(); box.textContent = ""; }, Math.max(5000, text.length * 70));
}
/** Run an action, refresh the page data, and say what went wrong if it failed. */
async function act(work, done) {
  try {
    const out = await work();
    S = await api("state");
    render();
    if (done) toast(typeof done === "function" ? done(out) : done);
    return out;
  } catch (e) { toast(e.message); return null; }
}

// --- shared pieces ---------------------------------------------------------
const phone = (id) => S.phones.find((p) => p.id === id);
const notOut = (p) => p.launch && !p.launched;
const fails = (p) => p.rules.filter((r) => r.status === "fail");
const unknowns = (p) => p.rules.filter((r) => r.status === "unknown");
const variant = (p) => {
  const { ram_gb: r, storage_gb: s } = p.specs;
  return `${r ? r.value + " GB" : "RAM not confirmed"} / ${s ? s.value + " GB" : "storage not confirmed"}`;
};
const count = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

function failText(r) {
  if (r.key === "price") return `Price is ${exact(r.value - S.budget)} over budget`;
  if (r.key === "stock") return "Out of stock";
  return `${r.label}: ${show(r.key, r.value)}, needs ${r.need.charAt(0).toLowerCase() + r.need.slice(1)}`;
}
function reasons(p) {
  const list = el("ul", { class: "plain reasons" });
  fails(p).forEach((r) => list.append(el("li", { class: "bad" }, "✕ " + failText(r))));
  const u = unknowns(p);
  if (u.length) {
    const names = u.slice(0, 4).map((r) => r.label).join(", ");
    list.append(el("li", { class: "warn" }, `? Not confirmed: ${names}${u.length > 4 ? ` and ${u.length - 4} more` : ""}`));
  }
  if (!list.children.length) list.append(el("li", { class: "good" }, "✓ Passes every must-have rule"));
  return list;
}
function gapBar(p) {
  const top = Math.max(p.price, S.budget) * 1.12;
  const at = (S.budget / top) * 100;
  return el("div", { class: "gap", role: "img", "aria-label": `${exact(p.price)} against a budget of ${exact(S.budget)}` },
    el("i", { style: `width:${(p.price / top) * 100}%` }), el("b", { style: `left:${at}%` }),
    el("span", { style: `left:${at}%` }, "Budget " + rounded(S.budget)));
}
function launchText(p) {
  const l = p.launch;
  const date = l.date ? `${day(l.date)} (${l.confirmed ? "confirmed" : "expected"})` : "No India launch date yet";
  const price = l.price_low ? ` · ${rounded(l.price_low)}${l.price_high ? " to " + rounded(l.price_high) : ""} expected` : "";
  return date + price;
}
function stockText(p) {
  if (notOut(p)) return "Not launched yet";
  const b = p.best;
  const status = p.in_stock === true ? "In stock" : p.in_stock === false ? "Out of stock" : "Stock not confirmed";
  return b ? `${status} · ${b.shop}, checked ${when(b.checked_at)}` : status;
}
function card(p, { bar = true } = {}) {
  return el("article", { class: "card" },
    el("div", { class: "head" },
      el("div", {}, el("h3", {}, p.name), el("p", { class: "muted" }, variant(p))),
      el("p", notOut(p) || !p.price ? { class: "muted" } : { class: "price" }, notOut(p) ? "Upcoming" : priceText(p.price))),
    bar && p.price ? gapBar(p) : null,
    el("p", { class: "muted" }, p.launch && notOut(p) ? launchText(p) : stockText(p)),
    p.launch && p.launched ? el("p", { class: "warn" }, "Launch date has passed. Replace the expected details with the real ones.") : null,
    reasons(p),
    p.note ? el("p", { class: "muted" }, p.note) : null,
    p.brand_note ? el("p", { class: "muted" }, p.brand_note) : null,
    el("div", { class: "actions" },
      el("button", { class: "btn", onclick: () => openPhone(p.id) }, "Details"),
      p.best ? el("a", { class: "btn", href: p.best.url, target: "_blank", rel: "noopener noreferrer", style: "text-decoration:none" }, "Open " + p.best.shop) : null));
}
const block = (title, note, ...kids) => el("section", {}, el("div", {}, el("h2", {}, title), note ? el("p", { class: "muted" }, note) : null), ...kids);
const grid = (list, opts) => el("div", { class: "grid" }, list.map((p) => card(p, opts)));

function compactList(list) {
  return el("div", { class: "card" }, el("ul", { class: "plain rows" }, list.map((p) => el("li", {},
    el("div", {}, el("strong", {}, p.name), el("span", { class: "muted" }, "  " + (p.price ? rounded(p.price) : "")),
      el("p", { class: "muted" }, fails(p).map(failText).join(". "))),
    el("button", { class: "btn", onclick: () => openPhone(p.id), "aria-label": "Details of " + p.name }, "Details")))));
}

// --- tabs ------------------------------------------------------------------
const VIEWS = {
  buy() {
    const matches = S.phones.filter((p) => p.verdict === "match");
    const maybe = S.phones.filter((p) => p.verdict === "check" && !notOut(p) && p.list !== "upcoming");
    const out = S.phones.filter((p) => p.verdict === "reject" && p.list === "track");
    const near = S.phones.filter((p) => fails(p).length === 1 && p.over && !unknowns(p).length).sort((a, b) => a.over - b.over);
    const first = matches.length
      ? block("Ready to buy", "In stock and passing every must-have rule. Best match first.", grid(matches))
      : el("section", {}, el("div", { class: "empty" }, el("h2", {}, "No phone passes every rule right now"),
        near.length ? el("p", {}, `Closest: ${near.map((p) => `${p.name}, ${exact(p.over)} over budget`).join("; ")}. Everything else about ${near.length === 1 ? "it" : "them"} passes.`) : null,
        near.length ? el("div", {}, el("button", { class: "btn", onclick: () => go("watch") }, "Open the watch list")) : null));
    return [first, importBlock(),
      maybe.length ? block("Could match, needs checking", "Nothing fails, but some specs or the stock are not confirmed.", grid(maybe)) : null,
      out.length ? block("Ruled out", "Checked and rejected, with the reason.", compactList(out)) : null,
      searched(), addForm()];
  },
  watch() {
    const list = S.phones.filter((p) => p.list === "watch").sort((a, b) => (a.over || 1e9) - (b.over || 1e9));
    const c = S.config;
    return [block("Watch list", `Waiting for ${rounded(S.budget)} or less.`, list.length ? grid(list) : el("p", {}, "No phones on the watch list.")),
      block("Sale periods", `Watch list prices are checked every ${c.sale_check_hours} hours during a sale, and every ${c.normal_check_hours} hours otherwise.`,
        el("div", { class: "card" }, el("ul", { class: "plain rows" }, S.sales.map((s) => el("li", {},
          el("div", {}, el("strong", {}, s.name), el("p", { class: "muted" }, s.status)), el("span", {}, `${day(s.start).slice(0, -5)} to ${day(s.end)}`))))))];
  },
  upcoming() {
    const list = S.phones.filter((p) => p.list === "upcoming" || notOut(p))
      .sort((a, b) => (a.launch?.date || "9").localeCompare(b.launch?.date || "9"));
    const found = S.finds.filter((f) => f.kind === "upcoming" && f.reasons === "[]");
    const news = S.finds.filter((f) => f.kind === "news").sort((a, b) => b.at.localeCompare(a.at)).slice(0, 15);
    return [block("Upcoming phones", "They move to the buying list only once in stock and passing every rule.",
      list.length ? grid(list) : el("p", {}, "No upcoming phones.")),
      found.length ? block("Not launched in India", "Found by the search, with a guessed price under ₹45,000. Some may never come to India.", findList(found)) : null,
      news.length ? block("Launch news", "Headlines about the brands you accept.", findList(news)) : null, addForm("upcoming")];
  },
  compare() {
    if (!picks) {
      picks = new Set([...S.phones].filter((p) => !notOut(p)).sort((a, b) => (a.verdict === "match" ? 0 : fails(a).length + unknowns(a).length) - (b.verdict === "match" ? 0 : fails(b).length + unknowns(b).length) || b.score - a.score).slice(0, 3).map((p) => p.id));
    }
    const chosen = S.phones.filter((p) => picks.has(p.id));
    return [block("Compare", "The score adds up your preferences and brand order. AnTuTu counts for 40 of 100 points, the most of any spec. Anything not confirmed earns 0.",
      el("div", { class: "picks", role: "group", "aria-label": "Phones to compare" }, S.phones.map((p) => el("label", {},
        el("input", { type: "checkbox", checked: picks.has(p.id), onchange: (e) => { e.target.checked ? picks.add(p.id) : picks.delete(p.id); drawCompare(); } }), p.name))),
      el("div", { id: "compare" }, compareTable(chosen)))];
  },
  alerts() {
    return [block("Alerts", "Price drops, new matches and launch days.", S.alerts.length
      ? el("div", { class: "card" }, el("ul", { class: "plain rows" }, S.alerts.map((a) => el("li", {},
        el("div", {}, el(a.seen ? "span" : "strong", {}, a.text), el("p", { class: "muted" }, when(a.at))),
        phone(a.phone_id) ? el("button", { class: "btn", onclick: () => openPhone(a.phone_id) }, "Details") : null))))
      : el("div", { class: "empty" }, el("p", {}, "No alerts yet. You will see one here when a price drops or a phone starts to match.")))];
  },
};
const TABS = [["buy", "Buy"], ["watch", "Watch"], ["upcoming", "Upcoming"], ["compare", "Compare"], ["alerts", "Alerts"]];

function searchNote() {
  const err = S.discover_error && S.discover_error !== "-" ? el("p", { class: "warn" }, "Some pages could not be read. " + S.discover_error) : null;
  return [el("p", { class: "muted" }, S.discovered_at ? `Last searched ${when(S.discovered_at)}.` : "Not searched yet. Tap Check now to search."), err];
}
function findRow(f) {
  const why = JSON.parse(f.reasons).map(failText).join(". ");
  const text = f.kind === "news" ? "News" : why || (f.kind === "upcoming" ? "Nothing known fails so far" : "");
  return el("li", {}, el("div", {}, el("a", { href: f.url, target: "_blank", rel: "noopener noreferrer" }, f.name), f.price ? el("span", { class: "muted" }, "  " + rounded(f.price)) : null, el("p", { class: "muted" }, text)),
    f.kind === "rejected" ? null : el("button", { class: "btn", "aria-label": "Hide " + f.name, onclick: () => act(() => api("dismiss", { key: f.key })) }, "Hide"));
}
const findList = (list) => el("div", { class: "card" }, el("ul", { class: "plain rows" }, list.map(findRow)));
function searched() {
  const out = S.finds.filter((f) => f.kind === "rejected");
  return block("Phones the search ruled out", "Phones from the brands you accept, ₹20,000 to ₹45,000, checked against your rules.", ...searchNote(),
    out.length ? el("details", {}, el("summary", {}, `Show ${count(out.length, "phone")} and why`), findList(out)) : null);
}
let importDraft = { url: "", blocked: "" };
function importForm() {
  const field = (label, input) => el("label", { class: "field" }, label, input);
  const url = el("input", { name: "url", value: importDraft.url, placeholder: "Paste the link or the shared message", autocomplete: "off", "aria-label": "Phone page link" });
  const open = !!importDraft.blocked;
  const link = importDraft.url.match(/https:\/\/[^\s]+/)?.[0];
  const form = el("form", { class: "card", onsubmit: async (e) => {
    e.preventDefault();
    const d = Object.fromEntries(new FormData(form)), button = form.querySelector("button[type=submit]");
    button.disabled = true;
    button.textContent = "Reading the page…";
    try {
      const out = await api("import", { url: d.url || null, text: d.text || null, name: d.name || null });
      if (out.blocked) {
        importDraft = { url: d.url, blocked: out.blocked };
        form.replaceWith(importForm());
        return;
      }
      importDraft = { url: "", blocked: "" };
      S = await api("state");
      render();
      openPhone(out.id);
      const kept = out.differs.map((k) => SPECS[k][0].replace(/ \(.*/, "")).join(", ");
      toast(`${out.is_new ? "Added" : "Updated"} ${out.name}: ${count(out.added, "new spec")}.` + (kept ? ` The page disagrees on ${kept}. Your existing values were kept.` : ""));
    } catch (err) {
      toast(err.message);
      button.disabled = false;
      button.textContent = "Import";
    }
  } },
  field("Link from Amazon, Flipkart or 91mobiles", url),
  open ? el("p", { class: "warn", role: "alert" }, `This page could not be read automatically. ${importDraft.blocked}. You can paste its text instead.`) : null,
  el("details", { open }, el("summary", {}, "Paste the page text instead"),
    el("ol", { class: "steps" },
      el("li", {}, link ? el("a", { href: link, target: "_blank", rel: "noopener noreferrer" }, "Open the phone's page") : "Open the phone's page in your browser", " and scroll to its full specifications."),
      el("li", {}, "Press and hold any text, choose Select all, then Copy."),
      el("li", {}, "Paste it below.")),
    field("Page text", el("textarea", { name: "text", rows: 5, maxlength: 600000 })),
    field("Phone name, only if it cannot be read", el("input", { name: "name", maxlength: 80, autocomplete: "off" }))),
  el("div", {}, el("button", { class: "btn primary", type: "submit" }, "Import")));
  return form;
}
const importBlock = () => block("Import a phone", "Reads the specs, and the price where the page is clear about the variant, then checks every rule.", importForm());
function addForm(list = "track") {
  const form = el("form", { class: "card", onsubmit: async (e) => {
    e.preventDefault();
    const d = new FormData(form);
    const got = await act(() => api("add", { name: d.get("name"), list: d.get("list") }), "Phone added");
    if (got) openPhone(got.id);
  } },
  el("div", { class: "fields" },
    el("label", {}, "Phone name, brand first", el("input", { name: "name", required: true, maxlength: 80, autocomplete: "off" })),
    el("label", {}, "List", select("list", [["track", "Check for buying"], ["watch", "Watch list"], ["upcoming", "Upcoming"]], list))),
  el("div", {}, el("button", { class: "btn" }, "Add phone")));
  return block("Add a phone by name", null, form);
}
function select(name, options, value) {
  return el("select", { name }, options.map(([v, text]) => el("option", { value: v, selected: v === value }, text)));
}

function drawCompare() { $("compare").replaceChildren(compareTable(S.phones.filter((p) => picks.has(p.id)))); }
function compareTable(list) {
  if (!list.length) return el("p", {}, "Pick at least one phone.");
  const higher = new Set(["antutu", "ram_gb", "storage_gb", "battery_mah", "charging_w", "android", "os_updates", "wifi"]);
  const row = (label, cells, best = -1) => el("tr", {}, el("th", { scope: "row" }, label),
    cells.map((c, i) => el("td", { class: Array.isArray(best) && best.includes(i) ? "best" : null }, c)));
  const winners = (vals, pick) => {
    const known = vals.filter((v) => v !== null && v !== undefined);
    if (known.length < 2 || new Set(known).size < 2) return -1;
    const top = pick(...known);
    return vals.flatMap((v, i) => (v === top ? [i] : []));
  };
  const body = [
    row("Score", list.map((p) => `${p.score} / 100`), winners(list.map((p) => p.score), Math.max)),
    row("Price", list.map((p) => priceText(p.price)), winners(list.map((p) => p.price), Math.min)),
    row("Rules", list.map((p) => {
      const f = fails(p).length, u = unknowns(p).length;
      return el("span", { class: f ? "bad" : u ? "warn" : "good" }, f ? `✕ ${count(f, "fail")}${u ? `, ${u} not confirmed` : ""}` : u ? `? ${u} not confirmed` : "✓ All pass");
    })),
    row("Stock", list.map(stockText)),
    ...Object.entries(SPECS).map(([k, [label]]) => {
      const vals = list.map((p) => p.specs[k]?.value);
      return row(label.replace(/ \((GB|mAh|W|years)\)/, ""), list.map((p, i) => {
        const bad = p.rules.some((r) => (r.key === k || (k === "ip" && r.key.startsWith("ip_"))) && r.status === "fail");
        return el("span", { class: vals[i] === undefined ? "muted" : bad ? "bad" : null }, (bad ? "✕ " : "") + show(k, vals[i]));
      }), higher.has(k) ? winners(vals, Math.max) : -1);
    }),
  ];
  return el("div", { class: "scroll", tabindex: 0, role: "region", "aria-label": "Comparison table" }, el("table", { class: "compare" },
    el("thead", {}, el("tr", {}, el("th", {}, ""), list.map((p) => el("th", { scope: "col" }, p.name)))), el("tbody", {}, body)));
}

// --- price chart -----------------------------------------------------------
function chart(p) {
  // One dot a day: the lowest price seen in any shop. The table lists every reading.
  const daily = new Map();
  for (const h of p.history) if (!(daily.get(h.at.slice(0, 10))?.price <= h.price)) daily.set(h.at.slice(0, 10), h);
  const pts = [...daily].map(([d, h]) => ({ ...h, at: d, t: new Date(d + "T00:00:00+05:30").getTime() }));
  if (!pts.length) return el("p", { class: "muted" }, "No prices recorded yet.");
  const W = Math.min(innerWidth, 680) - 56, H = 230, L = 62, R = 18, T = 18, B = 28;
  const vals = pts.map((x) => x.price).concat(S.budget);
  const lo = Math.floor((Math.min(...vals) - 1500) / 5000) * 5000, hi = Math.ceil((Math.max(...vals) + 1500) / 5000) * 5000;
  const t0 = pts[0].t, t1 = pts[pts.length - 1].t;
  const x = (t) => (t1 === t0 ? (L + W - R) / 2 : L + ((t - t0) / (t1 - t0)) * (W - L - R));
  const y = (v) => T + ((hi - v) / (hi - lo)) * (H - T - B);
  const s = (tag, a, text) => {
    const n = document.createElementNS("http://www.w3.org/2000/svg", tag);
    Object.entries(a).forEach(([k, v]) => n.setAttribute(k, v));
    if (text) n.textContent = text;
    return n;
  };
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", tabindex: 0, "aria-label": `Price history of ${p.name}. The same numbers are in the table below.` });
  const step = hi - lo > 25000 ? 10000 : 5000;
  for (let v = lo; v <= hi; v += step) {
    svg.append(s("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: "var(--line)" }));
    if (v !== S.budget) svg.append(s("text", { x: L - 8, y: y(v) + 4, "text-anchor": "end" }, exact(v)));
  }
  svg.append(s("line", { x1: L, x2: W - R, y1: y(S.budget), y2: y(S.budget), stroke: "var(--ink)", "stroke-dasharray": "5 4" }),
    s("text", { x: L - 8, y: y(S.budget) + 4, "text-anchor": "end", style: "fill:var(--ink);font-weight:600" }, exact(S.budget)),
    s("text", { x: L + 4, y: y(S.budget) - 6, style: "fill:var(--ink)" }, "Budget"));
  if (t1 === t0) svg.append(s("text", { x: x(t0), y: H - 8, "text-anchor": "middle" }, day(pts[0].at)));
  else svg.append(s("text", { x: L, y: H - 8 }, day(pts[0].at)), s("text", { x: W - R, y: H - 8, "text-anchor": "end" }, day(pts[pts.length - 1].at)));
  svg.append(s("polyline", { points: pts.map((q) => `${x(q.t)},${y(q.price)}`).join(" "), fill: "none", stroke: "var(--series)", "stroke-width": 2, "stroke-linejoin": "round" }));
  if (pts.length <= 40) pts.forEach((q) => svg.append(s("circle", { cx: x(q.t), cy: y(q.price), r: 5, fill: "var(--series)", stroke: "var(--surface)", "stroke-width": 2 })));
  const hair = s("line", { y1: T, y2: H - B, stroke: "var(--muted)", visibility: "hidden" });
  svg.append(hair);
  const tip = el("div", { class: "tip", hidden: true });
  const box = el("div", { class: "chart" }, svg, tip);
  let at = pts.length - 1;
  const point = (i) => {
    at = Math.max(0, Math.min(pts.length - 1, i));
    const q = pts[at];
    hair.setAttribute("x1", x(q.t)); hair.setAttribute("x2", x(q.t)); hair.setAttribute("visibility", "visible");
    tip.replaceChildren(el("strong", {}, exact(q.price)), `${day(q.at)} · ${q.source}`);
    tip.hidden = false;
    const px = 12 + (x(q.t) / W) * (box.clientWidth - 24);
    tip.style.left = Math.max(4, Math.min(box.clientWidth - tip.offsetWidth - 4, px - tip.offsetWidth / 2)) + "px";
  };
  const hide = () => { tip.hidden = true; hair.setAttribute("visibility", "hidden"); };
  const track = (e) => {
    const r = svg.getBoundingClientRect(), mx = ((e.clientX - r.left) / r.width) * W;
    point(pts.reduce((best, q, i) => (Math.abs(x(q.t) - mx) < Math.abs(x(pts[best].t) - mx) ? i : best), 0));
  };
  svg.addEventListener("pointermove", track);
  svg.addEventListener("pointerdown", track);
  svg.addEventListener("pointerleave", hide);
  svg.addEventListener("focus", () => { if (svg.matches(":focus-visible")) point(at); });
  svg.addEventListener("blur", hide);
  svg.addEventListener("keydown", (e) => {
    const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (d) { e.preventDefault(); point(at + d); }
  });
  return box;
}

// --- phone details ---------------------------------------------------------
function sourceNode(p, key) {
  const src = p.specs[key.startsWith("ip_") ? "ip" : key]?.source;
  if (!src) return null;
  if (!src.startsWith("https://")) return src;
  return el("a", { href: src, target: "_blank", rel: "noopener noreferrer" }, new URL(src).hostname.replace(/^www\./, ""));
}
const MARK = { pass: ["✓", "good", "Pass"], fail: ["✕", "bad", "Fail"], unknown: ["?", "warn", "Not confirmed"] };

function openPhone(id) {
  const p = phone(id), dlg = $("dialog");
  const again = async (work, done) => { if (await act(work, done)) openPhone(id); };
  const table = (rows) => el("div", { class: "scroll" }, el("table", {}, el("tbody", {}, rows)));
  const extras = ["processor", "glass", "body", "front_sensor", "nfc", "front_af"];

  const offers = el("div", { class: "card" }, p.offers.length ? el("ul", { class: "plain rows" }, p.offers.map((o) => el("li", {},
    el("div", {}, el("a", { href: o.url, target: "_blank", rel: "noopener noreferrer" }, o.shop), " ", o.price ? exact(o.price) : "No price yet",
      el("p", { class: "muted" }, `${o.in_stock === true ? "In stock" : o.in_stock === false ? "Out of stock" : "Stock not confirmed"}${o.checked_at ? ", checked " + when(o.checked_at) : ""}${o.stale && o.checked_at ? " (old)" : ""}`),
      o.error ? el("p", { class: "warn" }, `Last try failed: ${o.error}`) : null,
      manual(o)),
    el("button", { class: "btn danger", "aria-label": `Remove ${o.shop} link`, onclick: () => confirm("Remove this shop link?") && again(() => api("offer", { id, offer_id: o.id, remove: true })) }, "Remove")))) : el("p", { class: "muted" }, "No shop links yet, so the price cannot be checked automatically."),
  linkForm());

  function manual(o) {
    const f = el("form", { onsubmit: (e) => {
      e.preventDefault();
      const d = new FormData(f);
      again(() => api("offer", { id, offer_id: o.id, price: Number(d.get("price")), in_stock: { yes: true, no: false, "": null }[d.get("stock")] }), "Price saved");
    } }, el("div", { class: "fields" },
      el("label", {}, "Price you see (₹)", el("input", { name: "price", type: "number", min: 1000, max: 500000, step: 1, required: true, inputmode: "numeric" })),
      el("label", {}, "In stock?", select("stock", [["yes", "Yes"], ["no", "No"], ["", NC]], "yes"))),
    el("div", {}, el("button", { class: "btn" }, "Save price")));
    return el("details", {}, el("summary", {}, "Enter price by hand"), f);
  }
  function linkForm() {
    const f = el("form", { onsubmit: (e) => { e.preventDefault(); again(() => api("offer", { id, url: new FormData(f).get("url") }), "Link added. Tap Check price to read it."); } },
      el("label", { class: "field" }, `Add a shop link (${S.shops.join(", ")})`, el("input", { name: "url", type: "url", required: true, placeholder: "https://" })),
      el("div", {}, el("button", { class: "btn" }, "Add link")));
    return f;
  }
  function editForm() {
    const input = (k, [label, kind]) => {
      const v = p.specs[k]?.value;
      let field;
      if (kind === "bool") field = select(k, [["", NC], ["true", "Yes"], ["false", "No"]], v === undefined ? "" : String(v));
      else if (Array.isArray(kind)) field = select(k, [["", NC], ...[...new Set([...kind, ...(v ? [v] : [])])].map((o) => [o, o])], v || "");
      else field = el("input", { name: k, type: kind === "int" ? "number" : "text", min: kind === "int" ? 0 : null, maxlength: 80, value: v ?? null, placeholder: NC, autocomplete: "off" });
      return el("label", {}, label, field);
    };
    const l = p.launch;
    const f = el("form", { onsubmit: (e) => {
      e.preventDefault();
      const d = new FormData(f), specs = {};
      for (const [k, [, kind]] of Object.entries(SPECS)) {
        const text = d.get(k).trim();
        const v = text === "" ? null : kind === "int" ? Number(text) : kind === "bool" ? text === "true" : text;
        // Send only what changed, so untouched specs keep their original source.
        if (v !== (p.specs[k]?.value ?? null)) specs[k] = v;
      }
      const body = { id, specs, list: d.get("list") };
      if (d.get("list") === "upcoming" || l) body.launch = { date: d.get("date") || null, confirmed: d.get("confirmed") === "on",
        price_low: Number(d.get("price_low")) || null, price_high: Number(d.get("price_high")) || null };
      again(() => api("edit", body), "Saved");
    } }, el("div", { class: "fields" }, el("label", {}, "List", select("list", [["track", "Check for buying"], ["watch", "Watch list"], ["upcoming", "Upcoming"]], p.list)),
      Object.entries(SPECS).map(([k, d]) => input(k, d))),
    l || p.list === "upcoming" ? el("div", { class: "fields" },
      el("label", {}, "Launch date", el("input", { name: "date", type: "date", value: l?.date })),
      el("label", {}, "Expected price from (₹)", el("input", { name: "price_low", type: "number", value: l?.price_low })),
      el("label", {}, "Expected price to (₹)", el("input", { name: "price_high", type: "number", value: l?.price_high })),
      el("label", {}, "Date confirmed", el("input", { name: "confirmed", type: "checkbox", checked: l?.confirmed }))) : null,
    el("div", {}, el("button", { class: "btn primary" }, "Save specs")));
    return f;
  }

  dlg.replaceChildren(
    el("div", { class: "dhead" }, el("h2", { id: "dialog-title" }, p.name), el("button", { class: "btn", onclick: () => dlg.close() }, "Close")),
    el("div", { class: "dbody" },
      el("section", {}, el("p", { class: p.price && !notOut(p) ? "price" : "", style: "text-align:left" }, notOut(p) ? launchText(p) : priceText(p.price)),
        el("p", { class: "muted" }, variant(p) + " · " + stockText(p)), reasons(p),
        p.note ? el("p", { class: "muted" }, p.note) : null,
        el("div", { class: "actions" },
          p.offers.length ? el("button", { class: "btn primary", onclick: (e) => { e.target.disabled = true; e.target.textContent = "Checking…"; again(() => api("check", { id }), (r) => (r.failed ? `${count(r.failed, "shop")} could not be read. The last known price is kept.` : "Price updated")).then(() => { e.target.disabled = false; e.target.textContent = "Check price"; }); } }, "Check price") : null,
          el("button", { class: "btn danger", onclick: async () => { if (confirm(`Delete ${p.name} and its price history?`)) { dlg.close(); await act(() => api("remove", { id }), "Deleted"); } } }, "Delete"))),
      block("Price history", "Lowest price seen each day. Between two dots the price may have moved.", chart(p),
        p.history.length ? el("details", {}, el("summary", {}, "Show as a table"), table([...p.history].reverse().map((h) => el("tr", {}, el("td", {}, day(h.at)), el("td", {}, exact(h.price)), el("td", {}, h.source))))) : null),
      block("Shops", null, offers),
      block("Must-have rules", `${p.rules.filter((r) => r.status === "pass").length} of ${p.rules.length} pass`, table(p.rules.map((r) => {
        const [mark, cls, word] = MARK[r.status];
        return el("tr", {}, el("td", { class: cls }, el("span", { role: "img", "aria-label": word }, mark)),
          el("td", {}, r.label, el("p", { class: "muted" }, "Needs: " + r.need)),
          el("td", {}, show(r.key, r.value), el("p", { class: "muted" }, sourceNode(p, r.key))));
      }))),
      block("Other specs", null, table(extras.map((k) => el("tr", {}, el("td", {}, SPECS[k][0]), el("td", {}, show(k, p.specs[k]?.value), el("p", { class: "muted" }, sourceNode(p, k))))))),
      block(`Score ${p.score} / 100`, "Used only for ranking. It never rejects a phone.", table(p.score_parts.map((s) => el("tr", {}, el("td", {}, s.label), el("td", {}, typeof s.note === "number" ? inr.format(s.note) : s.note), el("td", {}, `${s.points} / ${s.max}`))))),
      el("details", {}, el("summary", {}, el("strong", {}, "Edit specs and list")), el("div", { style: "margin-top:12px" }, editForm()))));
  if (!dlg.open) { dlg.showModal(); dlg.scrollTop = 0; }
}

// --- page ------------------------------------------------------------------
function render() {
  const unseen = S.alerts.filter((a) => !a.seen).length;
  $("tabs").replaceChildren(...TABS.map(([id, label]) => el("button", { "aria-current": id === tab ? "page" : null, onclick: () => go(id) }, label + (id === "alerts" && unseen ? ` (${unseen})` : ""))));
  const checks = S.phones.flatMap((p) => p.offers.map((o) => o.checked_at)).filter((t) => t && t.length > 10).sort();
  $("status").textContent = S.checking ? (S.progress || "Checking prices") + "…" : checks.length ? `Prices last checked ${when(checks[checks.length - 1])}` : "Shops not checked yet";
  $("check").disabled = S.checking;
  const sale = S.sale ? el("p", { class: "sale" }, `${S.sale.name} are on (${S.sale.status.toLowerCase()}). Watch list prices are checked more often.`) : null;
  $("main").replaceChildren(...[sale, ...VIEWS[tab]()].filter(Boolean));
}
function go(id) {
  tab = id;
  history.replaceState(null, "", "#" + id);
  render();
  scrollTo(0, 0);
  if (id === "alerts" && S.alerts.some((a) => !a.seen)) api("seen", {}).then(() => S.alerts.forEach((a) => { a.seen = 1; })).catch(() => {});
}
$("check").addEventListener("click", async () => {
  if (await act(() => api("check", {}), "Checking prices and searching for new phones. This takes a few minutes.")) refresh();
});
async function refresh() {
  // Leave the page alone while something is open or being typed.
  if (document.hidden || $("dialog").open || document.activeElement?.matches("input,select,textarea")) return;
  // Do not wipe a form someone has started filling in.
  if ([...document.querySelectorAll("main input:not([type=checkbox]), main textarea")].some((f) => f.value)) return;
  try {
    const was = S?.checking;
    S = await api("state");
    render();
    if (was && !S.checking) toast("Check finished");
  } catch (e) { $("status").textContent = e.message; }
}
// Follow a running check closely, otherwise look once a minute.
async function loop() {
  await refresh();
  setTimeout(loop, S?.checking ? 4000 : 30000);
}
if (VIEWS[location.hash.slice(1)]) tab = location.hash.slice(1);
loop();
document.addEventListener("visibilitychange", refresh);
