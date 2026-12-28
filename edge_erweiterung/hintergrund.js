// Holt Aufträge vom Programm auf diesem Rechner und führt sie im angeklickten Tab aus.
let lauf = 0;
const fehlt = {};  // je Tab: Adressen eingebetteter Rahmen, für die Edge noch eine Erlaubnis braucht

// Eingebettete Seiten einer anderen Adresse gibt Edge erst nach Rückfrage frei
async function fremdeRahmen(tabId) {
  const r = await chrome.scripting.executeScript({target: {tabId, allFrames: true}, func: () =>
    [...document.querySelectorAll('iframe,frame')].filter(f => { const g = f.getBoundingClientRect(); return g.width > 250 && g.height > 150 && /^https:/.test(f.src) && new URL(f.src).origin !== location.origin; }).map(f => new URL(f.src).origin + '/*')});
  const aus = [];
  for (const o of new Set(r.flatMap(x => x.result || []))) if (!await chrome.permissions.contains({origins: [o]})) aus.push(o);
  return aus;
}

// Den einen Beleg, den das Programm gerade lädt, hält die Erweiterung an und liest ihn selbst. So entsteht keine Datei,
// die Edge in Adobe öffnen könnte. Klappt das nicht, läuft der Download ganz normal weiter.
let fangen = null;  // {tabId, bis}
const gefangen = {};  // Download-Nummer: {name, inhalt} oder {fehler}

// Läuft in der Seite, weil nur sie ihre eigenen Adressen und die Anmeldung hat
async function inhaltLesen(url) {
  if (new URL(url).origin !== location.origin) return null;
  const r = await fetch(url, {credentials: 'include'});
  if (!r.ok) return {fehler: 'Antwort ' + r.status};
  const b = await r.blob();
  const text = await new Promise((ja, nein) => { const l = new FileReader(); l.onload = () => ja(l.result); l.onerror = nein; l.readAsDataURL(b); });
  return {groesse: b.size, inhalt: text.slice(text.indexOf(',') + 1)};
}

async function abfangen(d, tabId) {
  const r = await chrome.scripting.executeScript({target: {tabId, allFrames: true}, func: inhaltLesen, args: [d.finalUrl || d.url]});
  const f = r.map(x => x.result).find(x => x && x.inhalt) || r.map(x => x.result).find(Boolean) || {fehler: 'liegt auf einer anderen Adresse'};
  if (f.fehler) return f;
  if (d.totalBytes > 0 && d.totalBytes !== f.groesse) return {fehler: 'zweiter Abruf liefert etwas anderes'};
  if (/pdf/i.test(d.mime) && !atob(f.inhalt.slice(0, 1368)).includes('%PDF')) return {fehler: 'zweiter Abruf liefert keine PDF'};
  return {name: d.filename, inhalt: f.inhalt};
}

chrome.downloads.onDeterminingFilename.addListener((d, vorschlagen) => {
  if (!fangen || Date.now() > fangen.bis) return;  // Downloads des Menschen bleiben, wie sie sind
  const {tabId} = fangen;
  fangen = null;
  (async () => {
    let f;
    try { f = await Promise.race([abfangen(d, tabId), new Promise(ja => setTimeout(ja, 40000, {fehler: 'dauert zu lange'}))]); }
    catch (e) { f = {fehler: String(e && e.message || e).slice(0, 100)}; }
    gefangen[d.id] = f;
    if (f.inhalt) await chrome.downloads.cancel(d.id); else vorschlagen();
  })();
  return true;  // Edge wartet so lange mit dem Speichern
});

// Viele Seiten geben die Datei gleich nach dem Klick wieder frei, dann wäre sie beim Lesen schon weg
const freigabeVerzoegern = () => {
  if (window.__steuerakteFrei) return;
  window.__steuerakteFrei = true;
  const frei = URL.revokeObjectURL.bind(URL);
  URL.revokeObjectURL = u => { setTimeout(frei, 45000, u); };
};

const zeichen = (text, titel, farbe = '#2c7a4b') => {
  chrome.action.setBadgeText({text});
  chrome.action.setBadgeBackgroundColor({color: farbe});
  chrome.action.setTitle({title: titel});
};

async function verbindung() {
  // Schreibt das Programm bei jedem Start neu; die Datei liegt nur in diesem Ordner
  const v = await (await fetch(chrome.runtime.getURL('verbindung.json'), {cache: 'no-store'})).json();
  return (weg, daten) => fetch(`http://127.0.0.1:${v.port}${weg}`, {
    method: 'POST', headers: {'X-Schluessel': v.schluessel}, body: JSON.stringify(daten || {}), signal: AbortSignal.timeout(25000)});
}

async function ausfuehren(tabId, a) {
  if (a.was === 'zurueck') { await chrome.tabs.goBack(tabId); return true; }
  if (a.was === 'fangen') {
    if (a.an) await chrome.scripting.executeScript({target: {tabId, allFrames: true}, world: 'MAIN', func: freigabeVerzoegern});
    fangen = a.an ? {tabId, bis: Date.now() + 95000} : null;
    return true;
  }
  if (a.was === 'inhalt') {
    const f = gefangen[a.id];
    delete gefangen[a.id];
    await chrome.downloads.erase({id: a.id});  // nur der Eintrag in der Liste, eine Datei gibt es nicht
    return f.inhalt;
  }
  if (a.was === 'downloads') {
    const alle = await chrome.downloads.search({startedAfter: a.seit, orderBy: ['startTime']});
    return alle.map(d => ({id: d.id, stand: (gefangen[d.id] || {}).inhalt ? 'gefangen' : d.state, datei: d.filename, name: (gefangen[d.id] || {}).name || '', grund: (gefangen[d.id] || {}).fehler || '', fehler: d.error || ''}));
  }
  if (a.was === 'download_weg') {  // nur die Datei, die dieser Lauf selbst geladen hat
    const [d] = await chrome.downloads.search({id: a.id});
    if (!d || d.filename !== a.datei) return true;  // schon weg oder ein fremder Download: nicht anfassen
    try { await chrome.downloads.removeFile(a.id); }
    catch (e) { if (!/deleted|exist/i.test(e.message)) return false; }  // noch in Adobe offen: später noch einmal
    await chrome.downloads.erase({id: a.id});
    return true;
  }
  const ziel = a.rahmen === null ? {tabId, allFrames: true} : {tabId, frameIds: [a.rahmen]};
  await chrome.scripting.executeScript({target: ziel, files: ['seite.js']});
  const r = await chrome.scripting.executeScript({target: ziel, func: (n, w) => window.__steuerakte[n](...w), args: [a.name, a.werte]});
  return r.filter(x => x.result !== null && x.result !== undefined).map(x => ({rahmen: x.frameId, wert: x.result}));
}

async function starten(tab) {
  const ich = ++lauf;
  // Muss vor jedem Warten stehen, sonst zählt es für Edge nicht mehr als Klick
  if (fehlt[tab.id]) { const origins = fehlt[tab.id]; delete fehlt[tab.id]; try { await chrome.permissions.request({origins}); } catch {} }
  let fremd = [];
  try { fremd = await fremdeRahmen(tab.id); } catch {}
  if (fremd.length) fehlt[tab.id] = fremd;
  let senden;
  try {
    senden = await verbindung();
    const r = await senden('/hallo', {version: chrome.runtime.getManifest().version, fremd: fremd.length});
    if (!r.ok) throw new Error('Schlüssel');
  } catch {
    zeichen('!', 'Bitte zuerst im Programm „Steuerakte sortieren“ auf Start klicken.', '#b3261e');
    return;
  }
  zeichen('an', 'Verbunden. Bitte in diesem Tab nicht klicken, solange das Programm arbeitet.');
  while (ich === lauf) {
    await chrome.storage.session.set({zuletzt: Date.now()});  // hält diesen Dienst wach
    let a;
    try { a = await (await senden('/auftrag')).json(); } catch { break; }
    if (a.was === 'ende') break;
    if (a.was === 'nichts') continue;
    let antwort;
    try { antwort = {nr: a.nr, ergebnis: await ausfuehren(tab.id, a)}; }
    catch (e) { antwort = {nr: a.nr, fehler: String(e && e.message || e).slice(0, 300)}; }
    try { await senden('/antwort', antwort); } catch { break; }
  }
  if (ich === lauf) zeichen('', 'Steuerakte: diesen Ordner sortieren');
}

chrome.action.onClicked.addListener(starten);
self.starten = starten;
