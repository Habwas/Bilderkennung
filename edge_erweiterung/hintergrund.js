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
  if (a.was === 'downloads') {
    const alle = await chrome.downloads.search({startedAfter: a.seit, orderBy: ['startTime']});
    return alle.map(d => ({id: d.id, stand: d.state, datei: d.filename, fehler: d.error || ''}));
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
