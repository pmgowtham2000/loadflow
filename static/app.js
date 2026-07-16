const STATES = ["Posted","Carrier Assigned","Rate Confirmed","Dispatched","In Transit","Delivered","POD Verified","Invoiced/Closed"];

async function api(path, method="GET", body=null, isForm=false) {
  const opts = {method, headers:{}};
  if (body && !isForm) { opts.headers["Content-Type"]="application/json"; opts.body=JSON.stringify(body); }
  if (body && isForm) { opts.body = body; }
  const res = await fetch(path, opts);
  let data = {};
  try { data = await res.json(); } catch(e) {}
  if (!res.ok) { throw new Error(data.error || `request failed (${res.status})`); }
  return data;
}

function stepperHtml(status) {
  const idx = STATES.indexOf(status);
  return `<div class="stepper">` + STATES.map((s,i)=>{
    let cls = "step";
    if (i < idx) cls += " done";
    if (i === idx) cls += " current";
    return `<div class="${cls}"><div class="dot"></div>${s}</div>`;
  }).join("") + `</div>`;
}

function badgeForLoad(load) {
  if (load.compliance_flag) return `<span class="badge flag">Compliance flag</span>`;
  return `<span class="badge ok">${load.status}</span>`;
}

function escapeHtml(str) {
  if (str === null || str === undefined) return "";
  return String(str).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}

function openModal(id) { document.getElementById(id).classList.add("open"); }
function closeModal(id) { document.getElementById(id).classList.remove("open"); }

function fmtMoney(n) { return n === null || n === undefined ? "—" : `$${Number(n).toLocaleString(undefined,{minimumFractionDigits:2, maximumFractionDigits:2})}`; }
