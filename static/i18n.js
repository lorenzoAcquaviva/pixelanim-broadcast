/* Lightweight client-side internationalization. Italian is the source language. */
(() => {
  const SUPPORTED = ['it', 'en'];
  const STORAGE_KEY = 'pixelanim.language';
  const dictionaries = {};
  let current = 'it';
  let observer;
  const originalText = new WeakMap();
  const lastText = new WeakMap();
  const originalAttrs = new WeakMap();

  const patterns = [
    [/^Errore PixelAnim: (.*)$/u, {it:'Errore PixelAnim: $1',en:'PixelAnim error: $1'}],
    [/^Errore board: (.*)$/u, {it:'Errore board: $1',en:'Board error: $1'}],
    [/^Errore salvataggio: (.*)$/u, {it:'Errore salvataggio: $1',en:'Save error: $1'}],
    [/^Errore caricamento: (.*)$/u, {it:'Errore caricamento: $1',en:'Loading error: $1'}],
    [/^Errore avvio: (.*)$/u, {it:'Errore avvio: $1',en:'Start error: $1'}],
    [/^Palinsesto avviato: (.*)$/u, {it:'Palinsesto avviato: $1',en:'Playlist started: $1'}],
    [/^Palinsesto fermato: (.*)$/u, {it:'Palinsesto fermato: $1',en:'Playlist stopped: $1'}],
    [/^Errore STOP: (.*)$/u, {it:'Errore STOP: $1',en:'STOP error: $1'}],
    [/^In riproduzione: (\d+) frame/u, {it:'In riproduzione: $1 frame',en:'Playing: $1 frames'}],
    [/^(\d+) frame per ciclo$/u, {it:'$1 frame per ciclo',en:'$1 frames per cycle'}],
    [/^PixelAnim non raggiungibile: (.*)$/u, {it:'PixelAnim non raggiungibile: $1',en:'PixelAnim is unreachable: $1'}],
    [/^Errore frame: (.*)$/u, {it:'Errore frame: $1',en:'Frame error: $1'}],
    [/^Errore render: (.*)$/u, {it:'Errore render: $1',en:'Render error: $1'}],
    [/^Servono da 1 a (\d+) grafi$/u, {it:'Servono da 1 a $1 grafi',en:'Between 1 and $1 graphs are required'}],
    [/^Board non trovata: (.*)$/u, {it:'Board non trovata: $1',en:'Board not found: $1'}],
    [/^Board (\d+)×(\d+) non supportata dal firmware$/u, {it:'Board $1×$2 non supportata dal firmware',en:'Board $1×$2 is not supported by the firmware'}],
    [/^Il grafo è incorporato in: (.*)$/u, {it:'Il grafo è incorporato in: $1',en:'The graph is embedded in: $1'}],
    [/^File di log non trovato: (.*)$/u, {it:'File di log non trovato: $1',en:'Log file not found: $1'}],
    [/^(\d+) nodi selezionati$/u, {it:'$1 nodi selezionati',en:'$1 nodes selected'}],
    [/^Grafi \((\d+)\)$/u, {it:'Grafi ($1)',en:'Graphs ($1)'}],
    [/^Transizioni \((\d+)\)$/u, {it:'Transizioni ($1)',en:'Transitions ($1)'}],
    [/^Backup inviato: (.*)$/u, {en:'Backup uploaded: $1'}],
    [/^Il font è usato da: (.*)$/u, {en:'The font is used by: $1'}],
    [/^Eliminare il font "(.*)"\?$/u, {en:'Delete the font "$1"?'}],
    [/^Abbassando l'altezza a (\d+) pixel le righe sotto verranno tagliate\. Continuare\?$/u, {en:'Lowering the height to $1 pixels will cut the rows below. Continue?'}],
    [/^Il carattere «(.*)» non è valido \(al massimo (\d+) colonne\)$/u, {en:'The character «$1» is not valid (at most $2 columns)'}],
    [/^(Il grafo usa|Alcuni grafi usano) font personalizzati \(([^\n]*)\), che non vengono esportati\.\nChi importa il file deve avere font con gli stessi nomi; altrimenti il testo verrà mostrato con il 5×7\.\n\nEsportare comunque\?$/u,
      {en:m => `${m[1] === 'Il grafo usa' ? 'The graph uses' : 'Some graphs use'} custom fonts (${m[2]}), which are not exported.\nWhoever imports the file needs fonts with the same names; otherwise the text will be shown with the 5×7 font.\n\nExport anyway?`}],
    [/^Collegamento riuscito \(cartella iniziale (.*?)\)(?:; impronta del server memorizzata: (.*))?$/u, {en:m => `Connection succeeded (initial folder ${m[1]})` + (m[2] ? `; server fingerprint stored: ${m[2]}` : '')}],
    [/^Accesso rifiutato dal server (FTP|SFTP)(.*)$/u, {en:m => `Access denied by the ${m[1]} server` + (m[2].startsWith(' (') ? ' (user, password or key)' : m[2])}],
    [/^L'impronta del server è cambiata \((.*)\): se è giusto, aggiornala nella credenziale$/u, {en:'The server fingerprint has changed ($1): if this is expected, update it in the credential'}],
    [/^Server non raggiungibile: (.*)$/u, {en:'Server unreachable: $1'}],
    [/^Certificato del server non valido: (.*)$/u, {en:'Invalid server certificate: $1'}],
    // Testi composti generati da app.js. Un template può essere una funzione (match, tr) dove tr traduce un pezzo.
    [/^(\d+) frame per ciclo \(anteprima dei primi (\d+)\)$/u, {en:'$1 frames per cycle (previewing the first $2)'}],
    [/^(\d+) frame$/u, {en:m => m[1] === '1' ? '1 frame' : `${m[1]} frames`}],
    [/^(\d+) righe$/u, {en:m => m[1] === '1' ? '1 line' : `${m[1]} lines`}],
    [/^(\d+) colori scelti tra quelli degli elementi\.$/u, {en:'$1 colors picked from those of the elements.'}],
    [/^(\d+) caselle su 15 in uso\. Gli elementi si agganciano al colore più vicino\.$/u, {en:'$1 of 15 slots in use. Elements snap to the nearest color.'}],
    [/^(\d+) disponibili$/u, {en:'$1 available'}],
    [/^(\d+) passi indietro disponibili$/u, {en:'$1 steps back available'}],
    [/^(.+) \(VUOTO = INVARIATO\)$/u, {en:(m, t) => t(m[1]) + ' (EMPTY = UNCHANGED)'}],
    [/^(.+) \(archiviato\)$/u, {en:'$1 (archived)'}],
    [/^#(\d+) \(non trovato\)$/u, {en:'#$1 (not found)'}],
    [/^#(\d+) \(non trovata\)$/u, {en:'#$1 (not found)'}],
    [/^Prova di «(.+)» in corso…$/u, {en:'Testing “$1”…'}],
    [/^(.+?): Connessione riuscita(.*)$/u, {en:'$1: Connection successful$2'}],
    [/^(.+?): Credenziali rifiutate \(401\)$/u, {en:'$1: Credentials rejected (401)'}],
    [/^(.+?): Non raggiungibile: (.+)$/u, {en:'$1: Unreachable: $2'}],
    [/^(.+?): Risposta (\d+)$/u, {en:'$1: Response $2'}],
    [/^(.+?): Prova non disponibile per questo tipo di credenziale$/u, {en:'$1: No test available for this type of credential'}],
    [/^(\d+) passi avanti disponibili$/u, {en:'$1 steps forward available'}],
    [/^Colore (\d+)$/u, {en:'Color $1'}],
    [/^Uscita numerica out(\d+)$/u, {en:'Numeric output out$1'}],
    [/^Ingresso (\S+)$/u, {en:'Input $1'}],
    [/^Verranno importati (\d+) frame$/u, {en:'$1 frames will be imported'}],
    [/^Importati (\d+) frame$/u, {en:'Imported $1 frames'}],
    [/^Importa (GIF|PNG) · (.*)$/u, {en:'Import $1 · $2'}],
    [/^Solo il frame corrente \((\d+) di (\d+)\)$/u, {en:'Current frame only ($1 of $2)'}],
    [/^Immagine importata nel frame (\d+)$/u, {en:'Image imported into frame $1'}],
    [/^Immagine non leggibile: (.*)$/u, {en:(m, tr) => `Unreadable image: ${tr(m[1])}`}],
    [/^Formato non supportato: servono GIF o PNG$/u, {en:'Unsupported format: GIF or PNG required'}],
    [/^Verranno importati (\d+) frame su (\d+) \(limite per (\d+)×(\d+)\) · (\d+)×(\d+)$/u, {en:'$1 of $2 frames will be imported (limit for $3×$4) · $5×$6'}],
    [/^Verranno importati (\d+) frame · (\d+)×(\d+)$/u, {en:'$1 frames will be imported · $2×$3'}],
    [/^Importati (\d+) frame su (\d+) \(gli altri superano il limite\) · (\d+)×(\d+) · durate originali$/u, {en:'Imported $1 of $2 frames (the rest exceed the limit) · $3×$4 · original durations'}],
    [/^Importati (\d+) frame · (\d+)×(\d+) · durate originali$/u, {en:'Imported $1 frames · $2×$3 · original durations'}],
    [/^Esportati (\d+) grafi\.$/u, {en:'Exported $1 graphs.'}],
    [/^Errore: ([\s\S]*)$/u, {en:(m, tr) => `Error: ${tr(m[1])}`}],
    [/^Eliminare l'utente "(.*)"\?$/u, {en:'Delete the user "$1"?'}],
    [/^Disattivato · Ultimo accesso: (.*)$/u, {en:'Disabled · Last sign-in: $1'}],
    [/^Ultimo accesso: (.*)$/u, {en:'Last sign-in: $1'}],
    [/^La password deve avere almeno (\d+) caratteri$/u, {en:'The password must be at least $1 characters long'}],
    [/^Troppi tentativi: riprova tra (\d+) min$/u, {en:'Too many attempts: try again in $1 min'}],
    [/^GIF esportata · (\S+) frame · (\d+)×(\d+) px$/u, {en:'GIF exported · $1 frames · $2×$3 px'}],
    [/^Errore esportazione GIF: (.*)$/u, {en:'GIF export error: $1'}],
    [/^Importati (\d+) grafi$/u, {en:'Imported $1 graphs'}],
    [/^Importare (\d+) grafi nel database\? Quelli con un nome già esistente verranno rinominati\.$/u, {en:'Import $1 graphs into the database? Those with an existing name will be renamed.'}],
    [/^Eliminare il grafo "(.*)"\?$/u, {en:'Delete the graph "$1"?'}],
    [/^Eliminare la fascia "(.*)" e i suoi elementi\?$/u, {en:'Delete the time slot "$1" and its items?'}],
    [/^Eliminare il palinsesto API "(.*)"\?$/u, {en:'Delete the API playlist "$1"?'}],
    [/^Eliminare "(.*)"\?$/u, {en:'Delete "$1"?'}],
    [/^Sostituire lo script attuale con l'esempio «(.*)»\?$/u, {en:(m, tr) => `Replace the current script with the «${tr(m[1])}» example?`}],
    [/^Sostituire il palinsesto con quello di "(.*)"\?$/u, {en:'Replace the playlist with the one from "$1"?'}],
    [/^Copiato da "(.*)"\.$/u, {en:'Copied from "$1".'}],
    [/^Avviato: in onda adesso la fascia "(.*)" \(non quello che stai modificando\)\.$/u, {en:'Started: the time slot "$1" is on air now (not the one you are editing).'}],
    [/^Avviato: in onda adesso il palinsesto base \(non quello che stai modificando\)\.$/u, {en:'Started: the base playlist is on air now (not the one you are editing).'}],
    [/^In onda: elemento (\d+)\/(\d+)$/u, {en:'On air: item $1/$2'}],
    [/^Board non raggiungibile: palinsesto sospeso, nuovo tentativo alle (\S+)$/u, {en:'Board unreachable: playlist paused, next attempt at $1'}],
    [/^In onda \(fascia "(.*)"\): elemento (\d+)\/(\d+)$/u, {en:'On air (time slot "$1"): item $2/$3'}],
    [/^Test Solo \(non salvato\): elemento (\d+)\/(\d+)$/u, {en:'Solo test (not saved): item $1/$2'}],
    [/^Test Solo non avviato: (.*)$/u, {en:(m, tr) => `Solo test not started: ${tr(m[1])}`}],
    [/^"(.*)" \(\+(\d+) in coda\)$/u, {en:'"$1" (+$2 queued)'}],
    [/^priorità (-?\d+)$/u, {en:'priority $1'}],
    [/^(\d+) palinsesti in coda$/u, {en:'$1 queued playlists'}],
    [/^limite (\d+)$/u, {en:'limit $1'}],
    [/^testo (\d+) fps$/u, {en:'text $1 fps'}],
    [/^(\d+)\/(\d+) messaggi in attesa$/u, {en:'$1/$2 queued messages'}],
    [/^Rimossi (\d+) messaggi\.$/u, {en:'Removed $1 messages.'}],
    [/^Messaggio in coda per "(.*)" \((.*) s, (.*) fps; (\d+) in attesa\)\.$/u, {en:'Message queued for "$1" ($2 s, $3 fps; $4 waiting).'}],
    [/^Pausa periodica: (.*)s ogni (.*)s \(±(.*)s\)\.$/u, {en:'Periodic pause: $1s every $2s (±$3s).'}],
    [/^Pausa periodica: ([\s\S]*)$/u, {en:(m, tr) => `Periodic pause: ${tr(m[1])}`}],
    [/^Eliminare (\d+) nodi selezionati\?$/u, {en:'Delete $1 selected nodes?'}],
    [/^⚠ FPS basso: il grafo si muoverà a (\S+) fps$/u, {en:'⚠ Low FPS: the graph will move at $1 fps'}],
    [/^(?:(?:Lun|Mar|Mer|Gio|Ven|Sab|Dom)(?: |$))+$/u, {en:(m, tr) => m[0].split(' ').map(tr).join(' ')}],
    [/^«Riempi»: l’immagine viene ingrandita fino a coprire (\d+)×(\d+) e ciò che esce (a sinistra o a destra|in alto o in basso) viene tagliato\. Il riquadro verde sull’originale è la parte che resta: trascinalo, oppure clicca un punto dell’originale per centrarlo lì \(i cursori servono per la regolazione fine\)\.$/u,
      {en:m => `«Fill»: the image is enlarged to cover ${m[1]}×${m[2]} and whatever sticks out ${m[3] === 'a sinistra o a destra' ? 'on the left or right' : 'at the top or bottom'} is cropped. The green box on the original is the part that remains: drag it, or click a point on the original to centre it there (the sliders are for fine tuning).`}],
    [/^Ingrandimento: pixel GIF per ogni punto \(1–32\)\.\nSuggerito (\d+) → (.*) px$/u, {en:'Scale: GIF pixels per dot (1–32).\nSuggested $1 → $2 px'}]
  ];

  function detectLanguage() {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (SUPPORTED.includes(saved)) return saved;
    const browser = (navigator.language || 'it').toLowerCase().split('-')[0];
    return SUPPORTED.includes(browser) ? browser : 'en';
  }

  async function loadDictionary(lang) {
    if (dictionaries[lang]) return dictionaries[lang];
    const response = await fetch(`/static/i18n/${lang}.json`, {cache:'no-cache'});
    if (!response.ok) throw new Error(`Unable to load ${lang} translations`);
    dictionaries[lang] = await response.json();
    return dictionaries[lang];
  }

  // Simboli iniziali di stato che non fanno parte del testo da cercare nel dizionario.
  const DECOR = /^((?:[●○•✉⚠✓]️?\s*)+)([\s\S]+)$/u;

  function lookup(raw, depth = 0) {
    const dict = dictionaries[current] || {};
    if (Object.prototype.hasOwnProperty.call(dict, raw)) return dict[raw];
    for (const [regex, templates] of patterns) {
      const match = raw.match(regex);
      if (!match) continue;
      const template = templates[current] ?? (current === 'it' ? raw : undefined);
      if (template === undefined) continue;
      if (typeof template === 'function') return template(match, part => lookup(part, depth + 1) ?? part);
      return template.replace(/\$(\d+)/g, (_, n) => match[Number(n)] || '');
    }
    if (depth > 6) return undefined;
    // Simboli in testa (●, ✉, ⚠…): traduce il resto.
    const decor = raw.match(DECOR);
    if (decor) {
      const rest = lookup(decor[2], depth + 1);
      return rest === undefined ? undefined : decor[1] + rest;
    }
    // Testi composti «a · b · c»: traduce ogni pezzo.
    if (raw.includes(' · ')) {
      const parts = raw.split(' · ');
      let changed = false;
      const out = parts.map(part => {
        const tr = lookup(part.trim(), depth + 1);
        if (tr === undefined) return part;
        changed = true;
        return tr;
      });
      return changed ? out.join(' · ') : undefined;
    }
    // «Etichetta: valore» con l'etichetta (comprensiva dei due punti) nel dizionario.
    const label = raw.match(/^([^:\n]{1,60}:)\s+([\s\S]+)$/u);
    if (label && Object.prototype.hasOwnProperty.call(dict, label[1])) {
      return dict[label[1]] + ' ' + (lookup(label[2], depth + 1) ?? label[2]);
    }
    return undefined;
  }

  function translate(value) {
    if (typeof value !== 'string' || !value.trim()) return value;
    if (current === 'it') return value;
    const leading = value.match(/^\s*/)?.[0] || '';
    const trailing = value.match(/\s*$/)?.[0] || '';
    const result = lookup(value.trim());
    return result === undefined ? value : leading + result + trailing;
  }

  function translateElement(root) {
    if (!root) return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    for (const node of nodes) translateTextNode(node);
    const elements = root.nodeType === Node.ELEMENT_NODE ? [root, ...root.querySelectorAll('*')] : [...root.querySelectorAll?.('*') || []];
    for (const el of elements) {
      for (const attr of ['title', 'placeholder', 'aria-label']) {
        if (el.hasAttribute?.(attr)) translateAttribute(el, attr);
      }
    }
  }

  function isUserContent(node) {
    const parent = node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement;
    return !!parent?.closest?.('[data-no-translate],input,textarea,code,pre,script,style');
  }

  function translateTextNode(node) {
    if (isUserContent(node)) return;
    const currentValue = node.nodeValue;
    const previousTranslation = lastText.get(node);
    const source = originalText.has(node) && previousTranslation === currentValue
      ? originalText.get(node) : currentValue;
    originalText.set(node, source);
    const next = translate(source);
    lastText.set(node, next);
    if (next !== currentValue) node.nodeValue = next;
  }

  function translateAttribute(el, attr) {
    // Placeholder, title e aria-label sono testi dell'interfaccia anche sugli <input> (il loro valore invece no).
    if (el.closest?.('[data-no-translate],code,pre,script,style')) return;
    let attrs = originalAttrs.get(el);
    if (!attrs) { attrs = new Map(); originalAttrs.set(el, attrs); }
    const currentValue = el.getAttribute(attr);
    const record = attrs.get(attr);
    const source = record && record.last === currentValue ? record.source : currentValue;
    const next = translate(source);
    attrs.set(attr, {source, last:next});
    if (next !== currentValue) el.setAttribute(attr, next);
  }

  async function setLanguage(lang, persist = true) {
    if (!SUPPORTED.includes(lang)) lang = 'en';
    try {
      await loadDictionary(lang);
      current = lang;
      document.documentElement.lang = lang;
      if (persist) localStorage.setItem(STORAGE_KEY, lang);
      translateElement(document.body);
      const selector = document.getElementById('languageSelect');
      if (selector) selector.value = lang;
      document.dispatchEvent(new CustomEvent('pixelanim:languagechange', {detail:{language:lang}}));
    } catch (error) {
      console.error('i18n:', error);
    }
  }

  // I dialoghi del browser non fanno parte del DOM: il loro testo va tradotto qui.
  const nativeAlert = window.alert.bind(window);
  const nativeConfirm = window.confirm.bind(window);
  const nativePrompt = window.prompt.bind(window);
  window.alert = message => nativeAlert(translate(String(message ?? '')));
  window.confirm = message => nativeConfirm(translate(String(message ?? '')));
  window.prompt = (message, value) => nativePrompt(translate(String(message ?? '')), value);

  window.t = (key, params = {}) => {
    let value = translate(key);
    for (const [name, replacement] of Object.entries(params)) {
      value = value.replaceAll(`{${name}}`, String(replacement));
    }
    return value;
  };
  window.setAppLanguage = setLanguage;
  window.getAppLanguage = () => current;

  document.addEventListener('DOMContentLoaded', async () => {
    current = detectLanguage();
    await setLanguage(current, false);
    const selector = document.getElementById('languageSelect');
    selector?.addEventListener('change', () => setLanguage(selector.value));
    observer = new MutationObserver(records => {
      for (const record of records) {
        if (record.type === 'characterData') {
          translateTextNode(record.target);
        } else {
          for (const node of record.addedNodes) {
            if (node.nodeType === Node.TEXT_NODE) {
              translateTextNode(node);
            } else if (node.nodeType === Node.ELEMENT_NODE) translateElement(node);
          }
          if (record.type === 'attributes') translateElement(record.target);
        }
      }
    });
    observer.observe(document.body, {subtree:true, childList:true, characterData:true, attributes:true, attributeFilter:['title','placeholder','aria-label']});
  });
})();
