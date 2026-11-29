// Kommentare und Abstimmung für die Bildergalerie (Cloudflare Worker + D1)
//
// GET  /api/bild?id=<bild>    Stimmen, eigene Stimme und freigegebene Kommentare
// POST /api/stimme            {bild, wert: 1 | -1 | 0}
// POST /api/kommentar         {bild, name, text}  -> wartet auf Freigabe
// GET  /verwaltung            Freigabe-Seite (Passwort = ADMIN_SCHLUESSEL)

const BILD = /^[a-z0-9-]{1,120}$/;
const STUNDE = 3600 * 1000;

function corsKoepfe(env, req) {
  const herkunft = req.headers.get("Origin") || "";
  const erlaubt = (env.ERLAUBTE_HERKUNFT || "").split(",").map((s) => s.trim());
  if (!erlaubt.includes(herkunft)) return {};
  return {
    "Access-Control-Allow-Origin": herkunft,
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "content-type",
    Vary: "Origin",
  };
}

function json(daten, status = 200, koepfe = {}) {
  return new Response(JSON.stringify(daten), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", ...koepfe },
  });
}

// Statt der IP-Adresse wird nur ein gesalzener Hash gespeichert.
async function kennung(req, env, zusatz = "") {
  const ip = req.headers.get("CF-Connecting-IP") || "unbekannt";
  const daten = new TextEncoder().encode(`${env.SALZ || ""}|${zusatz}|${ip}`);
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", daten));
  return [...hash.slice(0, 16)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function leseJson(req) {
  try {
    return await req.json();
  } catch {
    return {};
  }
}

async function bildDaten(req, env, url, cors) {
  const bild = url.searchParams.get("id") || "";
  if (!BILD.test(bild)) return json({ fehler: "bild" }, 400, cors);
  const ich = await kennung(req, env);
  const [summe, meine, liste] = await env.DB.batch([
    env.DB.prepare(
      "SELECT COALESCE(SUM(wert = 1), 0) AS plus, COALESCE(SUM(wert = -1), 0) AS minus FROM stimmen WHERE bild = ?"
    ).bind(bild),
    env.DB.prepare("SELECT wert FROM stimmen WHERE bild = ? AND kennung = ?").bind(bild, ich),
    env.DB.prepare(
      "SELECT name, text, zeit FROM kommentare WHERE bild = ? AND freigegeben = 1 ORDER BY zeit"
    ).bind(bild),
  ]);
  const s = summe.results[0] || {};
  return json(
    {
      plus: s.plus || 0,
      minus: s.minus || 0,
      meine: meine.results.length ? meine.results[0].wert : 0,
      kommentare: liste.results,
    },
    200,
    cors
  );
}

async function stimme(req, env, cors) {
  const d = await leseJson(req);
  if (!BILD.test(d.bild || "") || ![1, -1, 0].includes(d.wert)) return json({ fehler: "eingabe" }, 400, cors);
  const ich = await kennung(req, env);
  if (d.wert === 0) {
    await env.DB.prepare("DELETE FROM stimmen WHERE bild = ? AND kennung = ?").bind(d.bild, ich).run();
  } else {
    await env.DB.prepare(
      "INSERT INTO stimmen (bild, kennung, wert, zeit) VALUES (?, ?, ?, ?) " +
        "ON CONFLICT (bild, kennung) DO UPDATE SET wert = excluded.wert, zeit = excluded.zeit"
    )
      .bind(d.bild, ich, d.wert, Date.now())
      .run();
  }
  return json({ ok: true }, 200, cors);
}

// E-Mail-Hinweis über Resend (nur wenn RESEND_KEY und BENACHRICHTIGUNG gesetzt sind).
// Bewusst ohne Name und Text des Kommentars – nur der Hinweis, dass etwas wartet.
async function benachrichtige(env, bild, url) {
  if (!env.RESEND_KEY || !env.BENACHRICHTIGUNG) return;
  const verwaltung = `${url.origin}/verwaltung`;
  const r = await fetch("https://api.resend.com/emails", {
    method: "POST",
    headers: { Authorization: `Bearer ${env.RESEND_KEY}`, "content-type": "application/json" },
    body: JSON.stringify({
      from: env.ABSENDER || "Galerie <onboarding@resend.dev>",
      to: [env.BENACHRICHTIGUNG],
      subject: "Neuer Kommentar wartet auf Freigabe",
      text: `Zum Bild „${bild}“ ist ein neuer Kommentar eingegangen.\n\nFreigeben oder löschen:\n${verwaltung}\n`,
    }),
  });
  if (!r.ok) console.error("Resend", r.status, await r.text());
}

async function kommentar(req, env, cors, ctx, url) {
  const d = await leseJson(req);
  if (d.webseite) return json({ ok: true }, 200, cors); // Falle für Spam-Programme
  const name = String(d.name || "").trim().slice(0, 60);
  const text = String(d.text || "").trim().slice(0, 1000);
  if (!BILD.test(d.bild || "") || !name || text.length < 2) return json({ fehler: "eingabe" }, 400, cors);
  const ich = await kennung(req, env);
  const zaehler = await env.DB.prepare("SELECT COUNT(*) AS n FROM kommentare WHERE kennung = ? AND zeit > ?")
    .bind(ich, Date.now() - STUNDE)
    .first();
  if (zaehler.n >= 5) return json({ fehler: "zu_viele" }, 429, cors);
  await env.DB.prepare(
    "INSERT INTO kommentare (bild, name, text, zeit, freigegeben, kennung) VALUES (?, ?, ?, ?, 0, ?)"
  )
    .bind(d.bild, name, text, Date.now(), ich)
    .run();
  ctx.waitUntil(benachrichtige(env, d.bild, url).catch((e) => console.error(e)));
  return json({ ok: true }, 200, cors);
}

function heute() {
  return new Date().toLocaleDateString("sv-SE", { timeZone: "Europe/Berlin" }); // JJJJ-MM-TT
}

// Zählt einen Seitenaufruf. Die Kennung enthält das Datum und ist daher nicht über Tage verknüpfbar.
async function besuch(req, env, cors) {
  const ua = req.headers.get("User-Agent") || "";
  if (!/bot|crawl|spider|slurp|preview|headless/i.test(ua)) {
    const tag = heute();
    const ich = await kennung(req, env, tag);
    await env.DB.prepare(
      "INSERT INTO besuche (tag, kennung, aufrufe) VALUES (?, ?, 1) " +
        "ON CONFLICT (tag, kennung) DO UPDATE SET aufrufe = aufrufe + 1"
    )
      .bind(tag, ich)
      .run();
  }
  const r = await env.DB.prepare("SELECT COUNT(*) AS besuche FROM besuche").first();
  return json({ besuche: r.besuche }, 200, cors);
}

async function statistik(env) {
  const tag = heute();
  const [gesamt, heuteR, tage] = await env.DB.batch([
    env.DB.prepare("SELECT COUNT(*) AS besucher, COALESCE(SUM(aufrufe), 0) AS aufrufe FROM besuche"),
    env.DB.prepare("SELECT COUNT(*) AS besucher, COALESCE(SUM(aufrufe), 0) AS aufrufe FROM besuche WHERE tag = ?").bind(tag),
    env.DB.prepare(
      "SELECT tag, COUNT(*) AS besucher, SUM(aufrufe) AS aufrufe FROM besuche GROUP BY tag ORDER BY tag DESC LIMIT 30"
    ),
  ]);
  return { gesamt: gesamt.results[0], heute: heuteR.results[0], tage: tage.results };
}

function berechtigt(req, env) {
  const soll = env.ADMIN_SCHLUESSEL || "";
  return soll.length >= 12 && req.headers.get("Authorization") === `Bearer ${soll}`;
}

async function verwaltung(req, env, url) {
  if (url.pathname === "/verwaltung" && req.method === "GET") {
    return new Response(VERWALTUNG_SEITE, {
      headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" },
    });
  }
  if (!berechtigt(req, env)) return json({ fehler: "passwort" }, 401);
  if (url.pathname === "/verwaltung/liste" && req.method === "GET") {
    const r = await env.DB.prepare(
      "SELECT id, bild, name, text, zeit, freigegeben FROM kommentare ORDER BY freigegeben, zeit DESC LIMIT 300"
    ).all();
    return json({ kommentare: r.results });
  }
  if (url.pathname === "/verwaltung/statistik" && req.method === "GET") {
    return json(await statistik(env));
  }
  if (url.pathname === "/verwaltung/aktion" && req.method === "POST") {
    const d = await leseJson(req);
    const id = Number(d.id);
    if (!Number.isInteger(id)) return json({ fehler: "eingabe" }, 400);
    if (d.aktion === "freigeben") {
      await env.DB.prepare("UPDATE kommentare SET freigegeben = 1 WHERE id = ?").bind(id).run();
    } else if (d.aktion === "loeschen") {
      await env.DB.prepare("DELETE FROM kommentare WHERE id = ?").bind(id).run();
    } else {
      return json({ fehler: "aktion" }, 400);
    }
    return json({ ok: true });
  }
  return json({ fehler: "unbekannt" }, 404);
}

export default {
  async fetch(req, env, ctx) {
    const url = new URL(req.url);
    const cors = corsKoepfe(env, req);
    if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
    try {
      if (url.pathname === "/api/bild" && req.method === "GET") return await bildDaten(req, env, url, cors);
      if (url.pathname === "/api/stimme" && req.method === "POST") return await stimme(req, env, cors);
      if (url.pathname === "/api/besuch" && req.method === "POST") return await besuch(req, env, cors);
      if (url.pathname === "/api/kommentar" && req.method === "POST") return await kommentar(req, env, cors, ctx, url);
      if (url.pathname.startsWith("/verwaltung")) return await verwaltung(req, env, url);
      return json({ fehler: "unbekannt" }, 404, cors);
    } catch (e) {
      console.error(e);
      return json({ fehler: "server" }, 500, cors);
    }
  },
};

const VERWALTUNG_SEITE = `<!doctype html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>Kommentare freigeben</title>
<style>
body{margin:0;background:#f3f0ea;color:#22201d;font:16px/1.5 system-ui,sans-serif}
main{max-width:760px;margin:0 auto;padding:32px 16px}
h1{font:400 1.8rem Georgia,serif;margin:0 0 16px}
.k{background:#fff;border-radius:8px;padding:12px 14px;margin:10px 0;box-shadow:0 1px 3px rgba(0,0,0,.1)}
.k.offen{border-left:4px solid #c27b00}.k.frei{border-left:4px solid #2e7d32;opacity:.75}
.meta{color:#6f6a62;font-size:.85rem}.text{white-space:pre-wrap;margin:6px 0}
button{font:inherit;padding:6px 12px;border-radius:6px;border:1px solid #999;background:#fff;cursor:pointer;margin-right:6px}
input{font:inherit;padding:6px 10px;width:260px}
</style></head><body><main>
<h1>Kommentare freigeben</h1>
<form id="anmelden"><input type="password" id="pw" placeholder="Passwort" autocomplete="current-password"> <button>Anmelden</button></form>
<div id="statistik" class="k" hidden></div>
<p id="hinweis" class="meta"></p><div id="liste"></div>
</main><script>
var pw=sessionStorage.getItem('pw')||'';
function anfrage(pfad,daten){return fetch(pfad,{method:daten?'POST':'GET',headers:{'Authorization':'Bearer '+pw,'content-type':'application/json'},body:daten?JSON.stringify(daten):undefined})}
function laden(){anfrage('/verwaltung/liste').then(function(r){if(r.status===401){document.getElementById('hinweis').textContent=pw?'Passwort falsch.':'';return null}return r.json()}).then(function(d){if(!d)return;
document.getElementById('anmelden').hidden=true;var l=document.getElementById('liste');l.textContent='';
var offen=d.kommentare.filter(function(k){return !k.freigegeben}).length;
document.getElementById('hinweis').textContent=offen+' Kommentar(e) warten auf Freigabe.';
d.kommentare.forEach(function(k){var e=document.createElement('div');e.className='k '+(k.freigegeben?'frei':'offen');
var m=document.createElement('div');m.className='meta';m.textContent=new Date(k.zeit).toLocaleString('de-DE')+' · '+k.bild+' · '+k.name+(k.freigegeben?' · freigegeben':' · wartet');
var t=document.createElement('div');t.className='text';t.textContent=k.text;e.appendChild(m);e.appendChild(t);
if(!k.freigegeben){var f=document.createElement('button');f.textContent='Freigeben';f.onclick=function(){anfrage('/verwaltung/aktion',{id:k.id,aktion:'freigeben'}).then(laden)};e.appendChild(f)}
var x=document.createElement('button');x.textContent='Löschen';x.onclick=function(){if(confirm('Kommentar löschen?'))anfrage('/verwaltung/aktion',{id:k.id,aktion:'loeschen'}).then(laden)};e.appendChild(x);
l.appendChild(e)})})}
function statistik(){anfrage('/verwaltung/statistik').then(function(r){return r.ok?r.json():null}).then(function(s){if(!s)return;
var b=document.getElementById('statistik');b.hidden=false;b.textContent='';
var h=document.createElement('div');h.innerHTML='<b>Besucher</b>';b.appendChild(h);
var z=document.createElement('div');z.textContent='Heute: '+s.heute.besucher+' Besucher, '+s.heute.aufrufe+' Aufrufe · Gesamt: '+s.gesamt.besucher+' Besuche, '+s.gesamt.aufrufe+' Aufrufe';b.appendChild(z);
var t=document.createElement('div');t.className='meta';t.textContent='Letzte Tage: '+s.tage.map(function(d){return d.tag.slice(8,10)+'.'+d.tag.slice(5,7)+'. '+d.besucher}).join(' · ');b.appendChild(t)})}
var altLaden=laden;laden=function(){altLaden();statistik()};
document.getElementById('anmelden').onsubmit=function(e){e.preventDefault();pw=document.getElementById('pw').value;sessionStorage.setItem('pw',pw);laden()};
if(pw)laden();
</script></body></html>`;
