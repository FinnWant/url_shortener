// Dashboard: lists links with clicks-over-time charts, built on
// GET /api/links and GET /api/links/{code}/stats?days=N.
const $ = id => document.getElementById(id);
const KEY = "admin_token";  // shared with /admin
const msg = t => { $("msg").textContent = t || ""; };
const token = () => sessionStorage.getItem(KEY);

function show() {
  const ok = !!token();
  $("login").hidden = ok; $("app").hidden = !ok;
  if (ok) load();
}
async function api(path) {
  const r = await fetch(path, {headers: {Authorization: "Bearer " + token()}});
  if (r.status === 401) { sessionStorage.removeItem(KEY); show(); throw new Error("Invalid token"); }
  if (!r.ok) throw new Error(`${path}: ${r.status} ${r.statusText}`);
  return r.json();
}
// Untrusted strings (targets, referrers) only ever go through textContent.
function el(tag, text, cls) {
  const n = document.createElement(tag);
  if (text !== undefined) n.textContent = text;
  if (cls) n.className = cls;
  return n;
}
// Run fn over items with at most `n` requests in flight.
async function pool(items, n, fn) {
  const out = new Array(items.length); let i = 0;
  const worker = async () => { while (i < items.length) { const k = i++; out[k] = await fn(items[k]); } };
  await Promise.all(Array.from({length: Math.min(n, items.length)}, worker));
  return out;
}
const top = (items, key, k = 3) =>
  items.length ? items.slice(0, k).map(i => `${i[key]} (${i.clicks})`).join(", ") : "none";

function card(link, s) {
  const c = el("section", undefined, "card");
  const h = el("h2"); const a = el("a", "/" + link.code); a.href = "/" + link.code;
  h.appendChild(a); c.appendChild(h);
  c.appendChild(el("p", link.target, "target"));
  const inRange = s.clicks_per_day.reduce((t, d) => t + d.clicks, 0);
  const meta = el("div", undefined, "meta");
  meta.appendChild(el("span", `${inRange} in range · ${s.clicks} all time`));
  meta.appendChild(el("span", "Countries: " + top(s.countries, "country")));
  meta.appendChild(el("span", "Referrers: " + top(s.top_referrers, "referrer")));
  c.appendChild(meta);
  const chart = el("div"); c.appendChild(chart);
  barChart(chart, s.clicks_per_day.map(d => ({label: d.date, value: d.clicks})), {height: 140});
  // Table view of the same numbers (accessible / copyable).
  const det = el("details"); det.appendChild(el("summary", "Show daily numbers"));
  const t = el("table"); const hr = el("tr"); hr.append(el("th", "Date"), el("th", "Clicks"));
  t.appendChild(hr);
  for (const d of s.clicks_per_day) { const r = el("tr"); r.append(el("td", d.date), el("td", d.clicks)); t.appendChild(r); }
  det.appendChild(t); c.appendChild(det);
  return c;
}

let seq = 0;
async function load() {
  const mine = ++seq; msg();
  const days = Number($("range").value);
  try {
    const links = await api("/api/links");
    const stats = await pool(links, 4, l =>
      api(`/api/links/${encodeURIComponent(l.code)}/stats?days=${days}`).catch(e => ({error: e})));
    if (mine !== seq) return;  // a newer load started meanwhile
    const cards = $("cards"); cards.replaceChildren();
    let inRange = 0, total = 0, failed = 0;
    links.forEach((l, i) => {
      const s = stats[i];
      if (s.error) { failed++; return; }
      inRange += s.clicks_per_day.reduce((t, d) => t + d.clicks, 0); total += s.clicks;
      cards.appendChild(card(l, s));
    });
    $("t-links").textContent = links.length;
    $("t-range").textContent = inRange; $("t-total").textContent = total;
    $("t-range-lbl").textContent = `Clicks, last ${days} days`;
    $("empty").hidden = links.length > 0;
    if (failed) msg(`Could not load stats for ${failed} link(s).`);
  } catch (e) { if (mine === seq) msg(e.message); }
}

$("login").onsubmit = e => { e.preventDefault(); sessionStorage.setItem(KEY, $("token").value); $("token").value = ""; show(); };
$("logout").onclick = () => { sessionStorage.removeItem(KEY); $("cards").replaceChildren(); show(); };
$("range").onchange = load;
$("refresh").onclick = load;
show();
