const $ = id => document.getElementById(id);
const KEY = "admin_token"; // same sessionStorage key as /admin
const msg = t => { $("msg").textContent = t || ""; };
let gen = 0;

function token() { return sessionStorage.getItem(KEY); }
function show() {
  const ok = !!token();
  $("login").hidden = ok; $("app").hidden = !ok;
  if (ok) load();
}
async function api(path) {
  const r = await fetch(path, {headers: {Authorization: "Bearer " + token()}});
  if (r.status === 401) { sessionStorage.removeItem(KEY); show(); throw new Error("Invalid token"); }
  if (!r.ok) {
    let d = r.statusText;
    try { const j = await r.json(); d = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch (e) {}
    throw new Error(d);
  }
  return r.json();
}

function el(tag, text, cls) {
  const n = document.createElement(tag);
  if (text !== undefined) n.textContent = text;
  if (cls) n.className = cls;
  return n;
}
function table(title, head, rows, key, nameKey) {
  const box = el("div"); box.appendChild(el("h3", title));
  const t = el("table"), tr = el("tr");
  tr.append(el("th", head), el("th", "Clicks"));
  t.appendChild(el("thead")).appendChild(tr);
  const tb = el("tbody");
  if (!rows.length) { const r = el("tr"); r.appendChild(el("td", "No data")); tb.appendChild(r); }
  for (const x of rows) { const r = el("tr"); r.append(el("td", x[nameKey]), el("td", String(x.clicks))); tb.appendChild(r); }
  t.appendChild(tb); box.appendChild(t);
  return box;
}

async function loadStats(code, days, body, my) {
  try {
    const s = await api(`/api/links/${encodeURIComponent(code)}/stats?days=${days}`);
    if (my !== gen) return;
    const chart = el("div", undefined, "chart");
    const total = s.clicks_per_day.reduce((a, d) => a + d.clicks, 0);
    body.replaceChildren(el("p", `${total} clicks in the last ${days} days`));
    body.appendChild(chart);
    if (s.clicks_per_day.length) barChart(chart, s.clicks_per_day.map(d => ({label: d.date, value: d.clicks})));
    const cols = el("div", undefined, "cols");
    cols.append(table("Top referrers", "Referrer", s.top_referrers || [], "referrer", "referrer"),
                table("Countries", "Country", s.countries || [], "country", "country"));
    body.appendChild(cols);
  } catch (e) { if (my === gen) msg(e.message); }
}

async function load() {
  const my = ++gen, days = $("range").value;
  msg("");
  try {
    const links = await api("/api/links");
    if (my !== gen) return;
    $("empty").hidden = links.length > 0;
    $("links").replaceChildren();
    for (const l of links) {
      const sec = el("section", undefined, "link");
      const h = el("h2"); h.append(el("a", "/" + l.code), el("span", " — " + l.clicks + " clicks total", "total"));
      h.firstChild.href = "/" + l.code;
      const body = el("div", "Loading…");
      sec.append(h, el("div", l.target, "target"), body);
      $("links").appendChild(sec);
      loadStats(l.code, days, body, my);
    }
  } catch (e) { if (my === gen) msg(e.message); }
}

$("login").onsubmit = e => { e.preventDefault(); sessionStorage.setItem(KEY, $("token").value); $("token").value = ""; show(); };
$("logout").onclick = () => { sessionStorage.removeItem(KEY); $("links").replaceChildren(); show(); };
$("range").onchange = load;
show();
