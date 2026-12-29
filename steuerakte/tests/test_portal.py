"""ADDISON Direkt nachgebaut: python -m pytest tests/test_portal.py   (öffnet Edge unsichtbar)"""

import http.server
import json
import threading

import pytest

pytest.importorskip("playwright")
from steuerakte import kategorien, portal

ZIELE = [kategorien.pfad(k, w) for k in kategorien.ALLE for w in ({"person": ["", "ehegatte"], "kind": ["Lena", "Paul"], "konto": ["ING 1", "DKB"],
                                                                "objekt": ["Weg 7"]}.get(k.je, [""]))]
_gruppen = list(dict.fromkeys(z[:-1] or z for z in ZIELE))
ZIELE.sort(key=lambda z: ([g[0] for g in _gruppen].index(z[0]), _gruppen.index(z[:-1] or z)))  # wie im Portal: je Kind alles beisammen
SEITE = """<!doctype html><meta charset=utf-8><style>.menu,.detail,.dlg{display:none}.auf{display:block!important}.baum{max-height:200px;overflow:auto}</style>
<nav><button class="punkt nav">⋮</button> Ordner</nav><main id=liste></main><div class=menu role=menu id=menu></div><div class=detail id=detail></div>
<div class=dlg role=dialog id=dlg></div><script>
const ZIELE=__ZIELE__, ART="__ART__"; let docs=["IMG_1.pdf","Scan (3).pdf","doppelt.pdf","doppelt.pdf"].map((n,i)=>({n,i})); window.log=[];
const $=id=>document.getElementById(id);
function zeigen(){ $('liste').innerHTML=''; for(const d of docs){ const c=document.createElement('div'); c.className='karte';
  c.innerHTML='<span class=titel></span><small>12.03.2026</small><span class=fuss><button class="punkt"><svg width=9 height=9></svg></button></span>';
  c.querySelector('.titel').textContent=d.n; c.querySelector('.titel').onclick=()=>detail(d); c.querySelector('.punkt').onclick=()=>menu(d); $('liste').append(c);} }
function menu(d){ const m=$('menu'); m.innerHTML=''; m.classList.add('auf'); for(const t of ['Verschieben','Kopieren','Bearbeiten','Sperren','Senden an eNachricht','Herunterladen','Löschen']){
  const b=document.createElement('div'); b.setAttribute('role','menuitem'); b.textContent=t; m.append(b); b.onclick=()=>{ log.push(t); m.classList.remove('auf');
   if(t==='Herunterladen'){ if(ART==='baum') window.open('/anzeige.pdf'); else { const a=document.createElement('a'); a.href='/laden/'+d.i; a.download=d.n; a.click(); } }
   if(t==='Verschieben') dialog(d); if(t==='Löschen') docs=[]; };} }
function detail(d){ const x=$('detail'); x.classList.add('auf'); x.innerHTML='<label>Notiz<input value="egal"></label><span id=b>Bezeichnung</span> <span id=w></span> <button id=zu>Schließen</button>';
  $('w').textContent=d.n; $('b').onclick=()=>{ $('w').innerHTML='<input id=f>'; $('f').value=d.n; $('f').onkeydown=e=>{ if(e.key==='Enter'){ d.n=$('f').value; zeigen(); $('w').textContent=d.n; } }; };
  $('zu').onclick=()=>x.classList.remove('auf'); }
function dialog(d){ const x=$('dlg'); let wahl=null; x.classList.add('auf'); x.innerHTML='<h2>Beleg verschieben</h2><div class=baum></div><button id=ab>Abbrechen</button><button id=los disabled>Verschieben</button>';
  const b=x.querySelector('.baum'); const el=(t,z)=>{ const e=document.createElement('div'); e.textContent=t; if(z) e.onclick=()=>{ wahl=z; $('los').disabled=false; }; b.append(e); };
  if(ART==='zeile') for(const z of ZIELE) el(z.join(': '),z);
  else if(ART==='select'){ const s=document.createElement('select'); s.innerHTML='<option>Bitte wählen</option>'; for(const z of ZIELE){ const o=document.createElement('option'); o.textContent=z.join(' : '); s.append(o);} s.onchange=()=>{ wahl=ZIELE[s.selectedIndex-1]; $('los').disabled=false; }; b.append(s); }
  else { let v=[]; for(const z of ZIELE){ z.forEach((t,i)=>{ if(i===z.length-1||v.slice(0,i+1).join()!==z.slice(0,i+1).join()) el(t,i===z.length-1?z:null); }); v=z; } }
  $('ab').onclick=()=>x.classList.remove('auf'); $('los').onclick=()=>{ log.push('->'+wahl.join('/')); docs=docs.filter(y=>y!==d); x.classList.remove('auf'); setTimeout(zeigen,300); }; }
document.addEventListener('keydown',e=>{ if(e.key==='Escape') $('menu').classList.remove('auf'); }); zeigen();
</script>"""


class Nachbau(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        pdf = "pdf" in self.path or "laden" in self.path
        art = self.path.strip("/") or "zeile"
        inhalt = b"%PDF-1.4 Test" if pdf else SEITE.replace("__ZIELE__", json.dumps(ZIELE)).replace("__ART__", art).encode()
        self.send_response(200)
        self.send_header("content-type", "application/pdf" if pdf else "text/html")
        self.end_headers()
        self.wfile.write(inhalt)


@pytest.fixture(scope="module")
def server():
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Nachbau)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}"
    s.shutdown()


@pytest.mark.parametrize("art", ["zeile", "baum", "select"])
def test_ablauf(server, tmp_path, monkeypatch, art):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(portal, "WARTEN", 4)
    p = portal.Portal(f"{server}/{art}", sichtbar=False)
    try:
        p.seite.evaluate("setTimeout(() => document.querySelector('main .punkt').click(), 1500)")
        p.lernen(sekunden=10)
        assert p.namen() == ["IMG_1.pdf", "Scan (3).pdf", "doppelt.pdf", "doppelt.pdf"]
        assert p.herunterladen("IMG_1.pdf", tmp_path, 1).read_bytes().startswith(b"%PDF")
        neu = p.umbenennen("IMG_1.pdf", "Spendenbescheinigung DRK 23.04.05")
        assert neu == "Spendenbescheinigung DRK 23.04.05.pdf"
        p.verschieben(neu, kategorien.NACH_SCHLUESSEL["spenden"], "")
        with pytest.raises(portal.PortalFehler, match="heißen gleich"):
            p.verschieben("doppelt.pdf", kategorien.NACH_SCHLUESSEL["spenden"], "")
        with pytest.raises(portal.PortalFehler, match="nicht eindeutig"):
            p.verschieben("Scan (3).pdf", kategorien.NACH_SCHLUESSEL["kind_betreuung"], "Unbekannt")
        p.verschieben("Scan (3).pdf", kategorien.NACH_SCHLUESSEL["kind_betreuung"], "Paul")
        log = p.seite.evaluate("log")
        assert [x for x in log if x.startswith("->")] == ["->Sonderausgaben/Spenden und Mitgliedsbeiträge", "->Kinder/Paul/Kinderbetreuung"]
        assert {x for x in log if not x.startswith("->")} == {"Herunterladen", "Verschieben"}
        assert p.namen() == ["doppelt.pdf", "doppelt.pdf"]
    finally:
        p.schliessen()


@pytest.mark.parametrize("baum", [False, True])
def test_jeder_bereich(baum):
    texte, wege, vorher = [], {}, ()
    for z in ZIELE:
        for i, t in enumerate(z) if baum else [(len(z) - 1, ": ".join(z))]:
            if i == len(z) - 1 or vorher[:i + 1] != z[:i + 1]:
                texte.append({"nr": len(texte), "text": t})
        wege[z], vorher = len(texte) - 1, z
    for k in kategorien.ALLE:
        for w in {"person": ["", "ehegatte"], "kind": ["Lena", "Paul"], "konto": ["ING 1", "DKB"], "objekt": ["Weg 7"]}.get(k.je, [""]):
            fund = portal.ziel_finden(texte, k, w)
            if k.schluessel.startswith("verkauf"):
                assert fund is None  # auf dem Screenshot gleich abgekürzt: lieber von Hand
            else:
                assert fund and fund["nr"] == wege[kategorien.pfad(k, w)], (k.schluessel, w, fund)


# So steht es seit dem 29.12.2026 in der Liste (Aufbau aus dem Fehlerbericht, Namen erfunden)
ECHT = ["Beleg verschieben", "Nicht zugeordnete Belege", "Sonstiges", "Allgemeine Angaben", "Sonderausgaben", "Außergewöhnliche Belastungen", "Haushaltsnahe Aufwendungen",
        "Vorsorgeaufwendungen", "Altersvorsorge", "Anlage N Stpfl", "Anlage N Ehegatte / Lebenspartner(in)", "Renten und andere Leistungen Stpfl",
        "Renten und andere Leistungen Ehegatte / Lebenspartner(in)", "Sonstige Einkünfte", "Beteiligungen", "Kinder - Lena", "Kinder - Paul", "Vermietung und Verpachtung",
        "Kapitalvermögen - ING DiBa AG, 1234567", "Kapitalvermögen - ING DiBa,", "Kapitalvermögen - DWS Invest Fonds, DE12 3456 7890 1234 5678 90", "Anlage EÜR",
        "Sonstige Sachverhalte", "Nicht steuerlich relevante Belege", "Abbrechen", "Verschieben"]


def test_echte_liste():
    def texte(**offen):
        zeilen = []
        for z in ECHT:
            zeilen += [z, *offen.get("unter", {}).get(z, [])]
        return [{"nr": i, "text": z} for i, z in enumerate(zeilen)]

    ing = "ING DiBa AG, 1234567"
    assert portal.auswahl_finden(texte()) == {"kind": ["Lena", "Paul"], "konto": [ing, "ING DiBa", "DWS Invest Fonds, DE12 3456 7890 1234 5678 90"], "objekt": []}
    k = kategorien.NACH_SCHLUESSEL
    assert portal.ziel_finden(texte(), k["kapital_ertraege"], ing) is None  # noch zugeklappt
    offen = {f"Kapitalvermögen - {ing}": ["Kapitalerträge", "Sonstiges"], "Kapitalvermögen - ING DiBa,": ["Kapitalerträge", "Sonstiges"], "Kinder - Paul": ["Schulgeld", "Kinderbetreuung"],
             "Anlage N Stpfl": ["Einnahmen", "Werbungskosten"], "Anlage N Ehegatte / Lebenspartner(in)": ["Einnahmen", "Werbungskosten"]}
    t = texte(unter=offen)
    for schluessel, wer, kopf in (("kapital_ertraege", ing, f"Kapitalvermögen - {ing}"), ("kapital_sonstiges", "ING DiBa", "Kapitalvermögen - ING DiBa,"),
                                  ("kind_betreuung", "Paul", "Kinder - Paul"), ("arbeit_einnahmen", "", "Anlage N Stpfl"),
                                  ("arbeit_werbungskosten", "ehegatte", "Anlage N Ehegatte / Lebenspartner(in)")):
        ziel = portal.ziel_finden(t, k[schluessel], wer)
        start = next(x["nr"] for x in t if x["text"] == kopf)
        assert ziel and ziel["text"] == k[schluessel].punkt and start < ziel["nr"] <= start + 2, schluessel
    assert portal.ziel_finden(t, k["kind_betreuung"], "Lena") is None  # Pauls Ordner gehören nicht zu Lena


@pytest.mark.parametrize("trenner", [": ", " / ", " - ", None])
def test_auswahl(trenner):
    zeilen, v = [], []
    for z in ZIELE:
        zeilen += [trenner.join(z)] if trenner else [t for i, t in enumerate(z) if z[: i + 1] != v[: i + 1] or i == len(z) - 1]
        v = z
    texte = [{"nr": i, "text": t} for i, t in enumerate(["Beleg verschieben", *zeilen, "Hinzufügen"], 1)]
    assert portal.auswahl_finden(texte) == {"kind": ["Lena", "Paul"], "konto": ["ING 1", "DKB"], "objekt": ["Weg 7"]}
    ohne = [t for t in texte if not any(n in t["text"] for n in ("Lena", "Paul", "ING 1", "DKB", "Weg 7"))]
    assert portal.auswahl_finden(ohne) == {"kind": [], "konto": [], "objekt": []}
