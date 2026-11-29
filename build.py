#!/usr/bin/env python3
"""Erzeugt aus dem Ordner bilder/ eine statische Galerie in _site/.

Aufruf:  python3 build.py [--bilder ORDNER] [--ziel ORDNER]

Dateinamen steuern Titel und Reihenfolge:
    2026-11-15_Herbstwald_im_Nebel.jpg  ->  Titel "Herbstwald im Nebel", November 2026
    2025_Stillleben.png                 ->  Titel "Stillleben", 2025
    Skizze.jpg                          ->  Titel "Skizze", Datum aus Git bzw. Dateidatum

Optional liegt neben dem Bild eine gleichnamige .txt-Datei:
    1. Zeile = Titel (ersetzt den Titel aus dem Dateinamen)
    weitere Zeilen = Beschreibung (Technik, Format, ...)
"""

import argparse
import datetime as dt
import html
import re
import shutil
import subprocess
import unicodedata
from pathlib import Path

from PIL import Image, ImageOps

BASIS = Path(__file__).resolve().parent
ENDUNGEN = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp"}
VORSCHAU_KANTE = 800    # px, längste Kante der Vorschaubilder
GROSS_KANTE = 2400      # px, längste Kante der Großansicht
MONATE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
          "August", "September", "Oktober", "November", "Dezember"]
# Dienst für Kommentare und Abstimmung (Ordner kommentare/); leer = ausgeschaltet
API_URL = "https://galerie-kommentare.jedi-painting.workers.dev"
NAMENSMUSTER =re.compile(r"^(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?[_\s-]+(.+)$")


def slug(text):
    text = text.replace("ß", "ss").replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    text = text.replace("Ä", "Ae").replace("Ö", "Oe").replace("Ü", "Ue")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower() or "bild"


def git_datum(datei):
    """Datum, an dem die Datei ins Repo kam (None, falls unbekannt)."""
    try:
        aus = subprocess.run(
            ["git", "log", "--diff-filter=A", "--follow", "--format=%aI", "--", datei.name],
            cwd=datei.parent, capture_output=True, text=True, timeout=20).stdout.split()
        return dt.datetime.fromisoformat(aus[-1]).date() if aus else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def lies_bild(datei):
    """Liefert Titel, Beschreibung, Sortierschlüssel und Datumsanzeige."""
    treffer = NAMENSMUSTER.match(datei.stem)
    if treffer:
        jahr, monat, tag, rest = treffer.groups()
        monat_i = int(monat) if monat and 1 <= int(monat) <= 12 else None
        sortierung = f"{jahr}-{monat_i or 0:02d}-{int(tag or 0):02d}"
        anzeige = f"{MONATE[monat_i - 1]} {jahr}" if monat_i else jahr
    else:
        rest = datei.stem
        datum = git_datum(datei) or dt.date.fromtimestamp(datei.stat().st_mtime)
        sortierung = datum.isoformat()
        anzeige = f"{MONATE[datum.month - 1]} {datum.year}"
    titel = re.sub(r"[_\s]+", " ", rest).strip()

    beschreibung = ""
    text = datei.with_suffix(".txt")
    if text.exists():
        zeilen = text.read_text(encoding="utf-8-sig").strip().splitlines()
        if zeilen:
            titel = zeilen[0].strip() or titel
            beschreibung = " ".join(z.strip() for z in zeilen[1:] if z.strip())
    return titel, beschreibung, sortierung, anzeige


def speichere(bild, kante, ziel):
    kopie = bild.copy()
    kopie.thumbnail((kante, kante), Image.LANCZOS)
    # Neu kodieren ohne EXIF: keine GPS-/Kameradaten in der Galerie
    kopie.save(ziel, "JPEG", quality=86, optimize=True, progressive=True)
    return kopie.size


def baue(bilder_ordner, ziel):
    if ziel.exists():
        shutil.rmtree(ziel)
    (ziel / "vorschau").mkdir(parents=True)
    (ziel / "gross").mkdir()

    dateien = sorted(d for d in bilder_ordner.rglob("*")
                     if d.is_file() and d.suffix.lower() in ENDUNGEN) if bilder_ordner.is_dir() else []
    eintraege, vergeben = [], set()
    for datei in dateien:
        try:
            with Image.open(datei) as roh:
                bild = ImageOps.exif_transpose(roh)
                if bild.mode in ("RGBA", "LA", "P"):
                    bild = bild.convert("RGBA")
                    grund = Image.new("RGB", bild.size, "white")
                    grund.paste(bild, mask=bild.split()[-1])
                    bild = grund
                else:
                    bild = bild.convert("RGB")
                name = basis = slug(datei.stem)
                zaehler = 2
                while name in vergeben:
                    name, zaehler = f"{basis}-{zaehler}", zaehler + 1
                vergeben.add(name)
                breite, hoehe = speichere(bild, VORSCHAU_KANTE, ziel / "vorschau" / f"{name}.jpg")
                speichere(bild, GROSS_KANTE, ziel / "gross" / f"{name}.jpg")
        except OSError as fehler:
            print(f"  übersprungen: {datei.name} ({fehler})")
            continue
        titel, beschreibung, sortierung, anzeige = lies_bild(datei)
        eintraege.append(dict(name=name, titel=titel, beschreibung=beschreibung,
                              sortierung=sortierung, anzeige=anzeige, b=breite, h=hoehe))
        print(f"  {datei.name}  ->  {titel} ({anzeige})")

    eintraege.sort(key=lambda e: (e["sortierung"], e["name"]), reverse=True)
    (ziel / "index.html").write_text(seite(eintraege), encoding="utf-8")
    (ziel / "info.html").write_text(INFOSEITE, encoding="utf-8")
    (ziel / ".nojekyll").touch()
    print(f"{len(eintraege)} Bilder -> {ziel / 'index.html'}")


def seite(eintraege):
    e = html.escape
    kacheln = []
    for i, x in enumerate(eintraege):
        unterzeile = " · ".join(t for t in (x["anzeige"], x["beschreibung"]) if t)
        lazy = "" if i < 6 else ' loading="lazy"'
        kacheln.append(
            f'<figure style="--r:{x["b"] / x["h"]:.4f}">'
            f'<a href="gross/{x["name"]}.jpg" data-id="{x["name"]}" data-jahr="{x["sortierung"][:4]}" '
            f'data-titel="{e(x["titel"])}" data-info="{e(unterzeile)}">'
            f'<img src="vorschau/{x["name"]}.jpg" width="{x["b"]}" height="{x["h"]}" '
            f'alt="{e(x["titel"])}"{lazy}></a>'
            f'<figcaption><strong>{e(x["titel"])}</strong><span>{e(unterzeile)}</span></figcaption>'
            f'</figure>')
    inhalt = ('<main class="galerie">' + "\n".join(kacheln) + "</main>") if kacheln else \
        '<p class="leer">Noch keine Bilder – die ersten Gemälde folgen bald.</p>'
    anzahl = f"{len(eintraege)} Gemälde" if eintraege else ""
    jahre = sorted({x["sortierung"][:4] for x in eintraege}, reverse=True)
    leiste = ""
    if eintraege:
        knoepfe = ['<button type="button" data-jahr="" aria-pressed="true">Alle</button>']
        knoepfe += [f'<button type="button" data-jahr="{j}" aria-pressed="false">{j}</button>' for j in jahre]
        leiste = ('<nav class="jahre" aria-label="Jahre">' + "".join(knoepfe) +
                  '<button type="button" id="abspielen" class="spiel">▶ Abspielen</button></nav>')
    return (VORLAGE.replace("{{INHALT}}", inhalt).replace("{{ANZAHL}}", anzahl)
            .replace("{{JAHRE}}", leiste).replace("{{API}}", API_URL))


VORLAGE = """<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Jedi Painting – Bilder</title>
<meta name="description" content="Gemäldegalerie von Jedi Painting">
<style>
:root{--grund:#f3f0ea;--text:#22201d;--leise:#6f6a62;--linie:#d9d4ca;--rahmen:#fff}
@media (prefers-color-scheme:dark){:root{--grund:#151413;--text:#ece8e1;--leise:#9a948a;--linie:#33302c;--rahmen:#201e1c}}
*{box-sizing:border-box}
body{margin:0;background:var(--grund);color:var(--text);font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
header{padding:56px 24px 28px;text-align:center}
h1{margin:0;font:400 clamp(2rem,6vw,3.4rem)/1.1 Georgia,"Times New Roman",serif;letter-spacing:.01em}
header p{margin:10px 0 0;color:var(--leise);font-size:.85rem;letter-spacing:.14em;text-transform:uppercase}
.galerie{display:flex;flex-wrap:wrap;gap:28px 20px;max-width:1500px;margin:0 auto;padding:16px 24px 64px}
.galerie::after{content:"";flex-grow:1000000}
figure{margin:0;min-width:0;flex-grow:calc(var(--r)*100);flex-basis:calc(var(--r)*300px)}
figure a{display:block;background:var(--rahmen);padding:8px;box-shadow:0 1px 2px rgba(0,0,0,.08),0 8px 24px rgba(0,0,0,.10);transition:transform .2s,box-shadow .2s}
figure a:hover,figure a:focus-visible{transform:translateY(-3px);box-shadow:0 2px 4px rgba(0,0,0,.1),0 14px 34px rgba(0,0,0,.18)}
figure img{display:block;width:100%;height:auto;aspect-ratio:var(--r);object-fit:cover}
figcaption{padding:10px 2px 0;font-size:.9rem}
figcaption strong{display:block;font:400 1.05rem/1.3 Georgia,serif}
figcaption span{color:var(--leise);font-size:.8rem}
.leer{text-align:center;color:var(--leise);padding:60px 24px}
footer{border-top:1px solid var(--linie);padding:24px;text-align:center;color:var(--leise);font-size:.8rem}
footer a{color:inherit}
.zaehler{display:inline-block;margin-top:8px;font-variant-numeric:tabular-nums;letter-spacing:.04em}
dialog{border:0;padding:0;margin:0;width:100vw;height:100dvh;max-width:none;max-height:none;background:rgba(12,11,10,.96);color:#eee}
dialog::backdrop{background:#000}
dialog[open]{display:flex;flex-direction:column;align-items:center;justify-content:center}
dialog img{max-width:calc(100vw - 24px);max-height:calc(100dvh - 96px);object-fit:contain;box-shadow:0 10px 60px rgba(0,0,0,.6)}
dialog p{margin:0;padding:12px 60px 0;text-align:center;font-size:.9rem;min-height:48px}
dialog p b{font:400 1.05rem Georgia,serif;margin-right:.6em}
dialog p span{color:#aaa}
dialog>button{position:absolute;border:0;background:none;color:#ddd;font-size:2rem;line-height:1;width:56px;height:56px;cursor:pointer;opacity:.75}
dialog>button:hover{opacity:1}
.reaktion{display:flex;gap:8px;justify-content:center;padding:8px 0 4px}
.reaktion button,#reden form button{font:inherit;font-size:.9rem;color:#eee;background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.25);border-radius:999px;padding:5px 14px;cursor:pointer}
.reaktion button[aria-pressed="true"]{background:#eee;color:#111}
#reden{position:absolute;top:0;right:0;bottom:0;width:min(380px,100vw);background:#1c1a18;color:#eee;padding:20px 18px;overflow-y:auto;box-shadow:-10px 0 40px rgba(0,0,0,.5);text-align:left}
#reden h2{font:400 1.3rem Georgia,serif;margin:0 40px 12px 0}
#reden-zu{position:absolute;top:10px;right:10px;border:0;background:none;color:#ddd;font-size:1.8rem;cursor:pointer}
#reden ol{list-style:none;margin:0 0 18px;padding:0}
#reden li{border-bottom:1px solid #333;padding:10px 0;font-size:.92rem;white-space:pre-wrap}
#reden li b{display:block;font-size:.8rem;color:#aaa;font-weight:400;margin-bottom:2px}
#reden input,#reden textarea{display:block;width:100%;font:inherit;font-size:.92rem;margin:0 0 8px;padding:8px;border-radius:6px;border:1px solid #555;background:#111;color:#eee}
#reden textarea{min-height:90px;resize:vertical}
#reden .falle{position:absolute;left:-9999px}
#reden .klein{font-size:.78rem;color:#aaa}#reden .klein a{color:inherit}
#meldung{font-size:.85rem;min-height:1.2em}
@media (max-width:600px){#reden{top:auto;height:75dvh;width:100vw;border-radius:14px 14px 0 0}}
#zu{top:6px;right:8px}#vor{right:4px;top:50%;margin-top:-28px}#rueck{left:4px;top:50%;margin-top:-28px}
.jahre{display:flex;flex-wrap:wrap;justify-content:center;gap:8px;max-width:1500px;margin:0 auto;padding:0 24px 20px}
.jahre button{font:inherit;font-size:.9rem;border:1px solid var(--linie);background:var(--rahmen);color:var(--text);border-radius:999px;padding:6px 14px;cursor:pointer}
.jahre button[aria-pressed="true"]{background:var(--text);color:var(--grund);border-color:var(--text)}
.jahre .spiel{border-color:var(--text);font-weight:600}
figure[hidden]{display:none}
#pause{top:6px;left:8px;font-size:1.4rem}
.fortschritt{position:absolute;left:0;bottom:0;height:3px;width:0;background:#ddd;opacity:.6}
@media (max-width:600px){.galerie{padding:8px 14px 48px;gap:22px 14px}figure{flex-basis:calc(var(--r)*220px)}header{padding-top:36px}}
</style>
</head>
<body>
<header>
<h1>Jedi Painting</h1>
<p>{{ANZAHL}}</p>
</header>
{{JAHRE}}
{{INHALT}}
<footer>© Andreas Jedek · Alle Rechte an den Bildern vorbehalten · <a href="info.html">Über diese Seite &amp; Datenschutz</a><br><span id="zaehler" class="zaehler" hidden></span></footer>
<dialog id="lupe" aria-label="Großansicht">
<button id="zu" aria-label="Schließen">×</button>
<button id="rueck" aria-label="Vorheriges Bild">‹</button>
<button id="vor" aria-label="Nächstes Bild">›</button>
<button id="pause" aria-label="Diashow anhalten" hidden>❚❚</button>
<img alt="">
<p><b></b><span></span></p>
<div class="reaktion" hidden>
<button type="button" id="plus" aria-pressed="false" aria-label="Gefällt mir">👍 <span>0</span></button>
<button type="button" id="minus" aria-pressed="false" aria-label="Gefällt mir nicht">👎 <span>0</span></button>
<button type="button" id="reden-auf">💬 <span>0</span> Kommentare</button>
</div>
<aside id="reden" hidden>
<button type="button" id="reden-zu" aria-label="Kommentare schließen">×</button>
<h2>Kommentare</h2>
<ol id="kommentarliste"></ol>
<form id="kommentarform">
<input name="name" maxlength="60" required placeholder="Ihr Name" autocomplete="nickname">
<textarea name="text" maxlength="1000" required placeholder="Ihr Kommentar zu diesem Bild"></textarea>
<input name="webseite" class="falle" tabindex="-1" autocomplete="off" aria-hidden="true">
<button type="submit">Absenden</button>
<p id="meldung" role="status"></p>
<p class="klein">Kommentare erscheinen erst nach Freigabe. Hinweise zum Datenschutz: <a href="info.html#kommentare">Über diese Seite</a></p>
</form>
</aside>
<div class="fortschritt"></div>
</dialog>
<script>
(function(){var API='{{API}}';if(!API||navigator.webdriver)return;
  fetch(API+'/api/besuch',{method:'POST'}).then(function(r){return r.json();}).then(function(d){
    var z=document.getElementById('zaehler');if(z&&d.besuche){z.textContent=Number(d.besuche).toLocaleString('de-DE')+' Besuche';z.hidden=false;}
  }).catch(function(){});})();
(function(){
  var alle=[].slice.call(document.querySelectorAll('.galerie a')),lupe=document.getElementById('lupe');
  if(!alle.length||!lupe.showModal)return;
  var bild=lupe.querySelector('img'),titel=lupe.querySelector('b'),info=lupe.querySelector('span'),
      pause=document.getElementById('pause'),balken=lupe.querySelector('.fortschritt'),
      knoepfe=[].slice.call(document.querySelectorAll('.jahre [data-jahr]')),
      links=alle,nr=0,takt=null,DAUER=4000;
  function zeige(i){
    nr=(i+links.length)%links.length;var a=links[nr];
    bild.src=a.href;bild.alt=a.dataset.titel;titel.textContent=a.dataset.titel;info.textContent=a.dataset.info;
    new Image().src=links[(nr+1)%links.length].href;
    lade(a);
    if(takt){balken.style.transition='none';balken.style.width='0';balken.offsetWidth;
      balken.style.transition='width '+DAUER+'ms linear';balken.style.width='100%';}
  }
  var API='{{API}}',reaktion=lupe.querySelector('.reaktion'),reden=document.getElementById('reden'),
      plus=document.getElementById('plus'),minus=document.getElementById('minus'),
      liste=document.getElementById('kommentarliste'),form=document.getElementById('kommentarform'),
      meldung=document.getElementById('meldung'),aktuell='',stand={meine:0};
  function zeigeDaten(d){
    stand=d;plus.querySelector('span').textContent=d.plus;minus.querySelector('span').textContent=d.minus;
    plus.setAttribute('aria-pressed',String(d.meine===1));minus.setAttribute('aria-pressed',String(d.meine===-1));
    document.querySelector('#reden-auf span').textContent=d.kommentare.length;liste.textContent='';
    d.kommentare.forEach(function(k){var li=document.createElement('li'),b=document.createElement('b');
      b.textContent=k.name+' · '+new Date(k.zeit).toLocaleDateString('de-DE');li.appendChild(b);
      li.appendChild(document.createTextNode(k.text));liste.appendChild(li);});
    if(!d.kommentare.length){var li=document.createElement('li');li.textContent='Noch keine Kommentare.';liste.appendChild(li);}
  }
  function lade(a){
    if(!API)return;aktuell=a.dataset.id;var id=aktuell;meldung.textContent='';
    fetch(API+'/api/bild?id='+encodeURIComponent(id)).then(function(r){return r.json();})
      .then(function(d){if(id===aktuell&&d.kommentare){reaktion.hidden=false;zeigeDaten(d);}}).catch(function(){});
  }
  function sende(pfad,daten){return fetch(API+pfad,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(daten)});}
  function stimme(wert){stopp();var neu=stand.meine===wert?0:wert,id=aktuell;
    sende('/api/stimme',{bild:id,wert:neu}).then(function(){lade(links[nr]);});}
  if(API){
    plus.onclick=function(){stimme(1);};minus.onclick=function(){stimme(-1);};
    document.getElementById('reden-auf').onclick=function(){stopp();reden.hidden=false;};
    document.getElementById('reden-zu').onclick=function(){reden.hidden=true;};
    form.onsubmit=function(e){e.preventDefault();var f=new FormData(form),id=aktuell;meldung.textContent='Wird gesendet …';
      sende('/api/kommentar',{bild:id,name:f.get('name'),text:f.get('text'),webseite:f.get('webseite')})
        .then(function(r){if(r.status===429){meldung.textContent='Zu viele Kommentare – bitte später noch einmal.';return;}
          if(!r.ok){meldung.textContent='Das hat nicht geklappt. Bitte Name und Text prüfen.';return;}
          form.text.value='';meldung.textContent='Danke! Ihr Kommentar erscheint nach Freigabe.';})
        .catch(function(){meldung.textContent='Keine Verbindung – bitte später noch einmal.';});};
  }
  function stopp(){if(takt){clearInterval(takt);takt=null;}pause.hidden=true;balken.style.transition='none';balken.style.width='0';}
  function start(){stopp();takt=setInterval(function(){zeige(nr+1);},DAUER);pause.hidden=false;}
  function filtere(jahr){
    links=alle.filter(function(a){return !jahr||a.dataset.jahr===jahr;});
    alle.forEach(function(a){a.parentNode.hidden=!!jahr&&a.dataset.jahr!==jahr;});
    knoepfe.forEach(function(k){k.setAttribute('aria-pressed',String(k.dataset.jahr===jahr));});
    var s=document.getElementById('abspielen');if(s)s.textContent='▶ '+(jahr?jahr+' abspielen':'Alle abspielen');
  }
  knoepfe.forEach(function(k){k.addEventListener('click',function(){filtere(k.dataset.jahr);});});
  var spiel=document.getElementById('abspielen');
  if(spiel){filtere('');spiel.addEventListener('click',function(){
    var b=links.slice().reverse();links=b;nr=0;lupe.showModal();start();zeige(0);});}
  alle.forEach(function(a){a.addEventListener('click',function(e){e.preventDefault();
    stopp();var aktiv=knoepfe.filter(function(k){return k.getAttribute('aria-pressed')==='true';})[0];
    filtere(aktiv?aktiv.dataset.jahr:'');zeige(links.indexOf(a));lupe.showModal();});});
  document.getElementById('zu').onclick=function(){lupe.close();};
  document.getElementById('vor').onclick=function(){stopp();zeige(nr+1);};
  document.getElementById('rueck').onclick=function(){stopp();zeige(nr-1);};
  pause.onclick=function(){stopp();};
  lupe.addEventListener('click',function(e){if(e.target===lupe)lupe.close();});
  lupe.addEventListener('keydown',function(e){
    if(/INPUT|TEXTAREA/.test(e.target.tagName))return;
    if(e.key==='ArrowRight'){stopp();zeige(nr+1);}if(e.key==='ArrowLeft'){stopp();zeige(nr-1);}
    if(e.key===' '){e.preventDefault();takt?stopp():start();}});
  var x0=null;
  lupe.addEventListener('touchstart',function(e){x0=e.touches[0].clientX;},{passive:true});
  lupe.addEventListener('touchend',function(e){if(x0===null)return;var d=e.changedTouches[0].clientX-x0;x0=null;if(Math.abs(d)>50){stopp();zeige(nr+(d<0?1:-1));}});
  lupe.addEventListener('close',function(){stopp();reden.hidden=true;var a=links[nr];var aktiv=knoepfe.filter(function(k){return k.getAttribute('aria-pressed')==='true';})[0];
    filtere(aktiv?aktiv.dataset.jahr:'');if(a)a.focus();});
})();
</script>
</body>
</html>
"""

INFOSEITE = """<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Über diese Seite – Jedi Painting</title>
<style>
:root{--grund:#f3f0ea;--text:#22201d;--leise:#6f6a62}
@media (prefers-color-scheme:dark){:root{--grund:#151413;--text:#ece8e1;--leise:#9a948a}}
body{margin:0;background:var(--grund);color:var(--text);font:16px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:680px;margin:0 auto;padding:48px 24px 64px}
h1{font:400 2.2rem/1.2 Georgia,serif;margin:0 0 24px}
h2{font:400 1.35rem/1.3 Georgia,serif;margin:36px 0 8px}
a{color:inherit}
.zurueck{color:var(--leise);font-size:.9rem}
</style>
</head>
<body>
<main>
<p class="zurueck"><a href="./">← Zur Galerie</a></p>
<h1>Über diese Seite</h1>
<p>Diese Galerie ist ein rein privates, nicht kommerzielles Hobby-Projekt von <strong>Andreas Jedek</strong>.
Die gezeigten Gemälde stehen nicht zum Verkauf; die Seite enthält keine Werbung.</p>
<p>Kontakt: über das GitHub-Profil <a href="https://github.com/Jedi-Painting">github.com/Jedi-Painting</a>.</p>

<h2>Urheberrecht</h2>
<p>Alle Gemälde und Fotos auf dieser Seite stammen von Andreas Jedek und sind urheberrechtlich geschützt.
Eine Verwendung, Vervielfältigung oder Bearbeitung ist nur mit vorheriger Zustimmung erlaubt.</p>

<h2>Datenschutz</h2>
<p>Verantwortlich für diese Seite ist Andreas Jedek (Kontakt siehe oben).</p>
<p>Diese Seite verwendet keine Cookies, keine Analyse- oder Tracking-Dienste und lädt keine Inhalte von Drittanbietern.
Es gibt keine Formulare; es werden von mir keine personenbezogenen Daten erhoben oder gespeichert.</p>
<p>Die Seite wird über GitHub Pages bereitgestellt, einen Dienst der GitHub, Inc. (USA).
Beim Aufruf verarbeitet GitHub technisch notwendige Zugriffsdaten, insbesondere die IP-Adresse,
um die Seite auszuliefern und den Dienst abzusichern. Rechtsgrundlage ist das berechtigte Interesse
an einer sicheren und zuverlässigen Bereitstellung (Art. 6 Abs. 1 lit. f DSGVO). Auf diese Daten habe ich keinen Zugriff.
Näheres steht in der
<a href="https://docs.github.com/de/site-policy/privacy-policies/github-general-privacy-statement">Datenschutzerklärung von GitHub</a>.</p>
<h2 id="kommentare">Kommentare und Bewertungen</h2>
<p>Zu jedem Bild können Sie freiwillig „Gefällt mir“ / „Gefällt mir nicht“ abstimmen und einen Kommentar schreiben.
Dafür werden der angegebene Name, der Kommentartext, Ihre Stimme und der Zeitpunkt gespeichert.
Ihre IP-Adresse wird nicht im Klartext gespeichert, sondern nur als unumkehrbar verschlüsselter Prüfwert (gesalzener Hash),
um Mehrfachabstimmungen und Spam zu begrenzen.
Kommentare werden erst nach Prüfung durch mich veröffentlicht; Name und Text sind dann für alle Besucher sichtbar.
Bitte geben Sie als Namen keine Daten an, die Sie nicht veröffentlicht sehen möchten.</p>
<p>Die Speicherung erfolgt bei Cloudflare, Inc. (USA), über den Dienst Cloudflare Workers.
Cloudflare verarbeitet beim Abruf technisch notwendige Zugriffsdaten wie die IP-Adresse.
Rechtsgrundlage ist Ihre Einwilligung durch das Absenden (Art. 6 Abs. 1 lit. a DSGVO) bzw. mein berechtigtes Interesse
am Schutz vor Missbrauch (Art. 6 Abs. 1 lit. f DSGVO). Näheres steht in der
<a href="https://www.cloudflare.com/de-de/privacypolicy/">Datenschutzerklärung von Cloudflare</a>.
Auf Wunsch lösche ich Ihren Kommentar – eine Nachricht über das GitHub-Profil genügt.</p>
<h2 id="besucher">Besucherzählung</h2>
<p>Um zu sehen, wie oft die Galerie besucht wird, zählt die Seite Aufrufe – ohne Cookies und ohne Tracking-Dienste.
Gespeichert werden je Tag nur ein Prüfwert, der aus IP-Adresse, Datum und einem geheimen Zufallswert gebildet wird
und nicht auf die IP-Adresse zurückgerechnet werden kann, sowie die Zahl der Aufrufe.
Weil der Prüfwert täglich wechselt, lassen sich Besuche verschiedener Tage nicht derselben Person zuordnen.
Die Zählung erfolgt ebenfalls über Cloudflare Workers (siehe oben); Rechtsgrundlage ist mein berechtigtes Interesse
an einer einfachen Reichweitenmessung (Art. 6 Abs. 1 lit. f DSGVO).</p>
<p>Nach der DSGVO haben Sie das Recht auf Auskunft, Berichtigung, Löschung, Einschränkung der Verarbeitung und Widerspruch
sowie das Recht, sich bei einer Datenschutz-Aufsichtsbehörde zu beschweren.</p>
</main>
</body>
</html>
"""

if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Baut die Bildergalerie.")
    p.add_argument("--bilder", type=Path, default=BASIS / "bilder", help="Ordner mit den Originalbildern")
    p.add_argument("--ziel", type=Path, default=BASIS / "_site", help="Ausgabeordner (wird neu angelegt)")
    a = p.parse_args()
    baue(a.bilder.resolve(), a.ziel.resolve())
