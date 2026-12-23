const $=id=>document.getElementById(id);
let animations=[],devices=[],editingId=null;
const JSONH={'Content-Type':'application/json'};
/* Sessione scaduta o chiusa (anche da un altro amministratore): qualunque risposta 401 delle API
   riporta alla pagina di accesso. */
{
  const _fetch=window.fetch.bind(window);
  window.fetch=async(...args)=>{
    const r=await _fetch(...args);
    const url=String(args[0]&&args[0].url||args[0]||'');
    if(r.status===401&&/^\/api\//.test(url)&&!/^\/api\/auth\//.test(url))location.replace('/login');
    return r;
  };
}

async function api(url,options={}){
  const r=await fetch(url,options);
  let d={};
  try{d=await r.json()}catch{}
  if(!r.ok){
    const msg=typeof d.detail==='string'?d.detail:
      Array.isArray(d.detail)?d.detail.map(x=>(x.msg||'').replace(/^Value error, /,'')).join('; '):
      'Errore richiesta';
    throw Error(window.t ? window.t(msg) : msg);
  }
  return d;
}

async function navigateTo(name){
  const onPlaylist = !$('playlistView').classList.contains('hidden');
  const onApiPlaylists = !$('apiPlaylistView').classList.contains('hidden');
  const onNodes    = !$('nodesView').classList.contains('hidden');
  const onSettings = !$('settingsView').classList.contains('hidden');
  if(onPlaylist && name!=='playlist'){
    if(plDirty&&!confirm('Hai modifiche non salvate al palinsesto: verranno perse. Continuare?'))return false;
    plDirty=false;plSoloClear();
    if(plPollTimer){clearInterval(plPollTimer);plPollTimer=null}
  }
  if(onApiPlaylists && name!=='api-playlists'){
    if(apiPlDirty&&!confirm('Hai modifiche non salvate ai palinsesti API: verranno perse. Continuare?'))return false;
    apiPlDirty=false;
    if(apiPlPollTimer){clearInterval(apiPlPollTimer);apiPlPollTimer=null}
  }
  if(onNodes && name!=='nodes'){
    if(ng.dirty&&!confirm('Hai modifiche non salvate ai nodi: verranno perse. Continuare?'))return false;
    ng.dirty=false;
    clearInterval(ngLoop);clearInterval(ngMinute);clearInterval(ngSecLoop);clearTimeout(ngPrevT);
    stopTick();
  }
  if(!$('fontsView').classList.contains('hidden') && name!=='fonts'){
    if(!fontConfirmLeave())return false;
    fontDirty=false;
  }
  if(onSettings && name!=='settings'){ await loadDevices($('device').value); }
  showView(name);
  return true;
}

/* ANIMAZIONI */
async function loadAnimations(){
  try{
    animations=await api('/api/animations');
    $('anim').replaceChildren();
    animations.forEach(a=>{const o=document.createElement('option');o.value=a.id;o.textContent=a.name;o.dataset.noTranslate='1';$('anim').appendChild(o)});
    $('anim').onchange=updateInfo;
    updateInfo();
    $('status').textContent=animations.length?'Animazioni caricate.':'Non ci sono animazioni salvate.';
  }catch(e){$('status').textContent='Errore PixelAnim: '+e.message}
}
function updateInfo(){
  const a=animations.find(x=>String(x.id)===$('anim').value);
  $('info').textContent=a?`${a.width}×8 · ${a.frame_count??'?'} frame`:'Nessuna animazione selezionata';
  if($('showPreview').checked)loadPreview();
}

/* BOARD */
// Icone predefinite delle board (SVG 24×24 a tratto). Una board può usare
// invece un PNG caricato dalle impostazioni, salvato come data URL.
const BOARD_ICONS=[
  ['matrix','Matrice LED','<rect x="3" y="3" width="18" height="18" rx="2.5"/><g fill="currentColor" stroke="none"><circle cx="8" cy="8" r="1.4"/><circle cx="12" cy="8" r="1.4"/><circle cx="16" cy="8" r="1.4"/><circle cx="8" cy="12" r="1.4"/><circle cx="12" cy="12" r="1.4"/><circle cx="16" cy="12" r="1.4"/><circle cx="8" cy="16" r="1.4"/><circle cx="12" cy="16" r="1.4"/><circle cx="16" cy="16" r="1.4"/></g>'],
  ['home','Casa','<path d="M3 11.5 12 4l9 7.5"/><path d="M5.5 10v10h13V10"/><path d="M10 20v-5h4v5"/>'],
  ['sofa','Soggiorno','<path d="M5 11V8a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v3"/><path d="M3 18v-5a2 2 0 0 1 4 0v1.5h10V13a2 2 0 0 1 4 0v5z"/><path d="M5 18v2M19 18v2"/>'],
  ['bed','Camera','<path d="M3 5v15M3 15h18v5M21 15v-2.5a3 3 0 0 0-3-3h-7V15"/><circle cx="7" cy="12" r="1.8"/>'],
  ['kitchen','Cucina','<path d="M5 9h11v6a4 4 0 0 1-4 4H9a4 4 0 0 1-4-4z"/><path d="M16 11h1.5a2.5 2.5 0 0 1 0 5H16"/><path d="M8.5 3.5v3M12.5 3.5v3"/>'],
  ['office','Ufficio','<rect x="3" y="4" width="18" height="12" rx="1.5"/><path d="M9 20h6M12 16v4"/>'],
  ['shop','Vetrina','<path d="M3 9 5 4h14l2 5"/><path d="M3 9a3 3 0 0 0 6 0 3 3 0 0 0 6 0 3 3 0 0 0 6 0"/><path d="M5 12v8h14v-8"/><path d="M10 20v-4h4v4"/>'],
  ['garden','Giardino','<path d="M12 3 6.5 10.5h3L5 17h14l-4.5-6.5h3z"/><path d="M12 17v4"/>'],
  ['kids','Cameretta','<path d="m12 3 2.8 5.9 6.2.7-4.7 4.2 1.4 6.2L12 16.8 6.3 20l1.4-6.2L3 9.6l6.2-.7z"/>'],
  ['heart','Cuore','<path d="M12 20s-7.5-4.6-9.2-9.4A4.6 4.6 0 0 1 12 7.5a4.6 4.6 0 0 1 9.2 3.1C19.5 15.4 12 20 12 20z"/>'],
  ['music','Musica','<path d="M9 18V5.5l11-2.2V16"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="17.5" cy="16" r="2.5"/>'],
  ['clock','Orologio','<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.2 2"/>']
];
const BOARD_ICON_DEFAULT='matrix';
// Elemento <span class="bi"> con l'icona della board (predefinita o PNG).
function boardIconEl(icon){
  const span=document.createElement('span');span.className='bi';
  if(typeof icon==='string'&&icon.startsWith('data:image/png;base64,')){
    const img=document.createElement('img');img.src=icon;img.alt='';span.appendChild(img);return span;
  }
  const def=BOARD_ICONS.find(x=>x[0]===icon)||BOARD_ICONS.find(x=>x[0]===BOARD_ICON_DEFAULT);
  span.innerHTML=`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${def[2]}</svg>`;
  return span;
}
let formIcon='';
function renderIconPicker(){
  const box=$('deviceIconPicker');box.replaceChildren();
  const isPng=formIcon.startsWith('data:');
  if(isPng){
    const b=document.createElement('button');b.type='button';b.className='active';b.title='Immagine caricata';
    b.appendChild(boardIconEl(formIcon));box.appendChild(b);
  }
  BOARD_ICONS.forEach(([id,label])=>{
    const b=document.createElement('button');b.type='button';b.title=label;
    if(!isPng&&(formIcon||BOARD_ICON_DEFAULT)===id)b.classList.add('active');
    b.appendChild(boardIconEl(id));
    b.onclick=()=>{formIcon=id;renderIconPicker()};
    box.appendChild(b);
  });
}
// Riduce l'immagine scelta a un PNG di al massimo 64×64 (proporzioni mantenute).
function loadIconFile(file){
  return new Promise((resolve,reject)=>{
    const url=URL.createObjectURL(file),img=new Image();
    img.onload=()=>{
      URL.revokeObjectURL(url);
      const k=Math.min(1,64/Math.max(img.width,img.height));
      const w=Math.max(1,Math.round(img.width*k)),h=Math.max(1,Math.round(img.height*k));
      const c=document.createElement('canvas');c.width=w;c.height=h;
      const ctx=c.getContext('2d');ctx.imageSmoothingEnabled=k<1;ctx.drawImage(img,0,0,w,h);
      resolve(c.toDataURL('image/png'));
    };
    img.onerror=()=>{URL.revokeObjectURL(url);reject(new Error('immagine non leggibile'))};
    img.src=url;
  });
}
async function loadDevices(keep=null){
  try{
    devices=await api('/api/devices');
    const s=$('device');s.replaceChildren();
    const o=document.createElement('option');o.value='';o.textContent='Seleziona una board…';s.appendChild(o);
    devices.forEach(d=>{const x=document.createElement('option');x.value=d.id;x.textContent=`${d.name} · ${d.host}:${d.port}`;x.dataset.noTranslate='1';s.appendChild(x)});
    if(keep&&devices.some(d=>String(d.id)===String(keep)))s.value=keep;
    syncMainBoardRotation();
    if(!devices.length)$('status').textContent='Nessuna board: aggiungila da ⚙ Impostazioni.';
    if(!$('monitorView').classList.contains('hidden')) renderMonitorGrid();
  }catch(e){$('status').textContent='Errore board: '+e.message}
}
function syncMainBoardRotation(){
  const selected=devices.find(d=>String(d.id)===String($('device').value));
  const boardRotate=!!selected?.rotate;
  $('rotate').checked=boardRotate;
  $('rotate').disabled=boardRotate;
  $('rotate').title=boardRotate
    ? 'Rotazione 180° già attiva nelle impostazioni della board.'
    : 'Ruota questa riproduzione di 180°.';
}
function renderBoards(){
  const box=$('boardList');box.replaceChildren();
  if(!devices.length){
    const p=document.createElement('p');p.className='muted';p.textContent='Nessuna board definita.';box.appendChild(p);return;
  }
  devices.forEach(d=>{
    const row=document.createElement('div');row.className='board';
    const info=document.createElement('div');info.className='board-info';
    const txt=document.createElement('div');
    const n=document.createElement('b');n.textContent=d.name;n.dataset.noTranslate='1';
    const h=document.createElement('span');h.className='muted';h.textContent=`${d.host}:${d.port} · ${d.width}×${d.height} · ${d.color?'colore':'mono'}${d.rotate?' · ruotata 180°':''} · testo ${d.text_fps||10} fps${d.autostart?' · autostart':''}`+(d.has_key?'':' · chiave mancante');
    txt.append(n,h);info.append(boardIconEl(d.icon),txt);
    const act=document.createElement('div');act.className='board-actions';
    const ed=document.createElement('button');ed.type='button';ed.className='small';ed.textContent='Modifica';ed.onclick=()=>openForm(d);
    const del=document.createElement('button');del.type='button';del.className='small danger';del.textContent='Elimina';del.onclick=()=>deleteDevice(d);
    act.append(ed,del);row.append(info,act);box.appendChild(row);
  });
}
function openForm(d=null){
  editingId=d?d.id:null;
  $('formTitle').textContent=d?'MODIFICA BOARD':'NUOVA BOARD';
  $('deviceName').value=d?.name||'';
  $('deviceHost').value=d?.host||'';
  $('devicePort').value=d?.port||6053;
  $('deviceWidth').value=String(d?.width||8);
  $('deviceHeight').value=String(d?.height||8);
  $('deviceColor').value=d?.color?'1':'0';
  $('deviceRotate').value=d?.rotate?'1':'0';
  $('deviceTextFps').value=d?.text_fps||10;
  formIcon=d?.icon||'';renderIconPicker();
  $('deviceKey').value='';
  $('deviceKey').placeholder=d?'Vuoto = mantieni':'Inserisci noise_psk';
  $('deviceForm').classList.remove('hidden');
  $('deviceName').focus();
}
function closeForm(){$('deviceForm').classList.add('hidden');editingId=null;$('deviceKey').value='';}
async function saveDevice(){
  const payload={
    name:$('deviceName').value.trim(), host:$('deviceHost').value.trim(),
    port:Number($('devicePort').value)||6053, api_key:$('deviceKey').value,
    width:Number($('deviceWidth').value), height:Number($('deviceHeight').value),
    color:$('deviceColor').value==='1', rotate:$('deviceRotate').value==='1',
    text_fps:Math.min(30,Math.max(1,Number($('deviceTextFps').value)||10)),
    icon:formIcon||''
  };
  try{
    const id=editingId;
    await api(id?`/api/devices/${id}`:'/api/devices',{method:id?'PUT':'POST',headers:JSONH,body:JSON.stringify(payload)});
    closeForm();
    await loadDevices($('device').value);
    renderBoards(); renderMsgDoc();
    $('settingsStatus').textContent='Board salvata.';
  }catch(e){$('settingsStatus').textContent='Errore salvataggio: '+e.message}
}
async function deleteDevice(d){
  if(!confirm(`Eliminare "${d.name}"?`))return;
  try{
    await api(`/api/devices/${d.id}`,{method:'DELETE'});
    await loadDevices($('device').value);
    renderBoards(); renderMsgDoc();
    $('settingsStatus').textContent='Board eliminata.';
  }catch(e){$('settingsStatus').textContent='Errore eliminazione: '+e.message}
}

/* MONITOR */


function renderMonitorGrid(){
  const box=$('monitorGrid');if(!box)return;
  box.replaceChildren();
  if(!devices.length){
    const p=document.createElement('p');p.className='muted';p.textContent='Nessuna board configurata.';box.appendChild(p);return;
  }
  devices.forEach(d=>{
    const st = monitorStates[d.id] || {};
    const isActive = !!st.active;
    const isRotate = !!st.rotate;
    const card=document.createElement('div');card.className='monitor-card';
    const title=document.createElement('h3');
    const nameSpan=document.createElement('span'); nameSpan.textContent=d.name; nameSpan.dataset.noTranslate='1';
    const ctrls=document.createElement('div'); ctrls.className='mon-controls';

    const labelActive=document.createElement('label');labelActive.className='mon-chk';
    const chkActive=document.createElement('input');chkActive.type='checkbox';chkActive.id=`mon_chk_${d.id}`;chkActive.checked=isActive;
    labelActive.append(chkActive, document.createTextNode(' Attivo'));

    const labelRotate=document.createElement('label');labelRotate.className='mon-chk';
    const chkRotate=document.createElement('input');chkRotate.type='checkbox';chkRotate.id=`mon_rot_${d.id}`;chkRotate.checked=isRotate;
    labelRotate.append(chkRotate, document.createTextNode(' 180°'));

    const btnPS=document.createElement('button');btnPS.type='button';btnPS.id=`mon_ps_${d.id}`;btnPS.className='mon-ps';
    btnPS.onclick = () => toggleBoardPlayback(d.id);

    ctrls.append(labelActive, labelRotate, btnPS);
    title.append(nameSpan, ctrls);

    const canvas=document.createElement('canvas');
    canvas.id=`mon_cv_${d.id}`;
    const basePx = Math.min(300, Math.max(80, d.width * 20));
    canvas.width = d.width * 20; canvas.height = d.height * 20;
    canvas.style.width = `${basePx}px`;
    canvas.style.height = `${Math.round(basePx * d.height / d.width)}px`;

    const info=document.createElement('div');info.className='info';info.id=`mon_info_${d.id}`;
    info.textContent = isActive ? 'In attesa…' : 'Spento';

    const bar=document.createElement('div');bar.className='timer-bar';
    const barInner=document.createElement('div');barInner.id=`mon_bar_${d.id}`;
    barInner.style.width = '0%'; bar.appendChild(barInner);

    card.append(title, canvas, info, bar); box.appendChild(card);
    updatePlayStopButton(d.id, st);

    chkActive.onchange = () => { if(chkActive.checked) activateMonitor(d.id, d); else deactivateMonitor(d.id); };
    chkRotate.onchange = () => {
      if(!monitorStates[d.id]) monitorStates[d.id] = {active: false};
      monitorStates[d.id].rotate = chkRotate.checked;
      if(monitorStates[d.id].active && monitorStates[d.id].frames) drawMonitorFrame(d.id, monitorStates[d.id]);
    };

    if (isActive && st.frames) {
      drawMonitorFrame(d.id, st);
      info.textContent = st.running ? `${st.frames.length} frame · ${st.fps} fps` : `In pausa`;
      updateBar(d.id, st);
    }
  });
}


function stopMonitorPolling(){ if (monitorPollTimer) { clearInterval(monitorPollTimer); monitorPollTimer = null; } }
function updateBar(did, st){
  const bar = $(`mon_bar_${did}`); if(!bar) return;
  if (!st || !st.active) { bar.style.width='0%'; return; }
  if (st.running) { bar.style.width='100%'; return; }
  const elapsed = Date.now() - (st.lastSeen || Date.now());
  const pct = Math.max(0, 100 - (elapsed / MONITOR_INACTIVITY_MS) * 100);
  bar.style.width = pct.toFixed(1) + '%';
}
function updatePlayStopButton(did, st){
  const btn = $(`mon_ps_${did}`); if (!btn) return;
  if (st && st.running) { btn.textContent='■ STOP'; btn.classList.add('stop'); btn.classList.remove('play'); }
  else { btn.textContent='▶ PLAY'; btn.classList.add('play'); btn.classList.remove('stop'); }
}
async function toggleBoardPlayback(did){
  const st = monitorStates[did] || {};
  if (st.running) {
    try {
      await api('/api/stop', { method:'POST', headers:JSONH, body:JSON.stringify({device_id:Number(did)}) });
      st.running = false; updatePlayStopButton(did, st);
      const info = $(`mon_info_${did}`); if (info) info.textContent='Fermato';
      updateBar(did, st);
    } catch (e) { alert('Errore fermando la board: ' + e.message); }
  } else {
    try {
      await api(`/api/devices/${did}/playlist/start`, { method:'POST' });
      st.running = true; updatePlayStopButton(did, st); pollMonitors();
    } catch (e) { alert('Impossibile avviare il palinsesto: ' + e.message); }
  }
}
/* MONITOR */
let monitorPollTimer=null;
let monitorStates={};
const MONITOR_INACTIVITY_MS = 120000;

function renderMonitorGrid(){
  const box=$('monitorGrid');if(!box)return;
  box.replaceChildren();
  if(!devices.length){
    const p=document.createElement('p');p.className='muted';p.textContent='Nessuna board configurata.';box.appendChild(p);return;
  }
  devices.forEach(d=>{
    const st = monitorStates[d.id] || {};
    const isActive = !!st.active;
    const isRotate = !!st.rotate;
    const card=document.createElement('div');card.className='monitor-card';
    const title=document.createElement('h3');
    const nameSpan=document.createElement('span'); nameSpan.textContent=d.name; nameSpan.dataset.noTranslate='1';
    const ctrls=document.createElement('div'); ctrls.className='mon-controls';

    const labelActive=document.createElement('label');labelActive.className='mon-chk';
    const chkActive=document.createElement('input');chkActive.type='checkbox';chkActive.id=`mon_chk_${d.id}`;chkActive.checked=isActive;
    labelActive.append(chkActive, document.createTextNode(' Attivo'));

    const labelRotate=document.createElement('label');labelRotate.className='mon-chk';
    const chkRotate=document.createElement('input');chkRotate.type='checkbox';chkRotate.id=`mon_rot_${d.id}`;chkRotate.checked=isRotate;
    labelRotate.append(chkRotate, document.createTextNode(' 180°'));

    const btnPS=document.createElement('button');btnPS.type='button';btnPS.id=`mon_ps_${d.id}`;btnPS.className='mon-ps';
    btnPS.onclick = () => toggleBoardPlayback(d.id);

    ctrls.append(labelActive, labelRotate, btnPS);
    title.append(nameSpan, ctrls);

    const canvas=document.createElement('canvas');
    canvas.id=`mon_cv_${d.id}`;
    const basePx = Math.min(300, Math.max(80, d.width * 20));
    canvas.width = d.width * 20; canvas.height = d.height * 20;
    canvas.style.width = `${basePx}px`;
    canvas.style.height = `${Math.round(basePx * d.height / d.width)}px`;

    const info=document.createElement('div');info.className='info';info.id=`mon_info_${d.id}`;
    info.textContent = isActive ? (st.noSignal ? 'Nessun segnale' : 'In attesa…') : 'Spento';

    const bar=document.createElement('div');bar.className='timer-bar';
    const barInner=document.createElement('div');barInner.id=`mon_bar_${d.id}`;
    barInner.style.width = '0%'; bar.appendChild(barInner);

    card.append(title, canvas, info, bar); box.appendChild(card);
    updatePlayStopButton(d.id, st);

    chkActive.onchange = () => { if(chkActive.checked) activateMonitor(d.id, d); else deactivateMonitor(d.id); };
    chkRotate.onchange = () => {
      if(!monitorStates[d.id]) monitorStates[d.id] = {active: false};
      monitorStates[d.id].rotate = chkRotate.checked;
      if(monitorStates[d.id].active && !monitorStates[d.id].noSignal && monitorStates[d.id].frames) {
        drawMonitorFrame(d.id, monitorStates[d.id]);
      }
    };

    if (isActive) {
      if (st.noSignal) {
        drawMonitorNoise(d.id, st);
      } else if (st.frames) {
        drawMonitorFrame(d.id, st);
        info.textContent = st.running ? `${st.frames.length} frame · ${st.fps} fps` : `In pausa`;
      }
      updateBar(d.id, st);
    }
  });
}

function startNoSignal(did, st, msg = 'Nessun segnale') {
  if (!st || !st.active) return;
  const info = $(`mon_info_${did}`);
  if (info) info.textContent = msg;
  if (st.noSignal && st.timer) return; // già in esecuzione

  if (st.timer) { clearInterval(st.timer); st.timer = null; }
  st.noSignal = true;
  st.rev = -1; // forza il ridisegno al ritorno del segnale

  drawMonitorNoise(did, st);
  st.timer = setInterval(() => {
    if (!st.active || !st.noSignal) return;
    drawMonitorNoise(did, st);
  }, 65); // ~15 FPS effetto neve
}

function activateMonitor(did, d){
  const prevRotate = (monitorStates[did] && monitorStates[did].rotate) || false;
  monitorStates[did] = {
    active: true, rotate: prevRotate, rev: -1, frames: null, fps: 8, k: 0,
    timer: null, lastSeen: Date.now(), running: false, noSignal: false,
    width: d.width, height: d.height
  };
  startNoSignal(did, monitorStates[did], 'Ricerca segnale…');
  pollMonitors();
  if(!monitorPollTimer) monitorPollTimer = setInterval(pollMonitors, 2000);
  updateBar(did, monitorStates[did]);
}

function deactivateMonitor(did){
  const st = monitorStates[did];
  if (st && st.timer) clearInterval(st.timer);
  monitorStates[did] = { active: false, rotate: (st && st.rotate) || false };
  const chkA = $(`mon_chk_${did}`); if (chkA) chkA.checked = false;
  const cvs = $(`mon_cv_${did}`);
  if (cvs) { const ctx = cvs.getContext('2d'); ctx.fillStyle='#000'; ctx.fillRect(0,0,cvs.width,cvs.height); }
  const info = $(`mon_info_${did}`); if (info) info.textContent = 'Spento';
  const bar = $(`mon_bar_${did}`); if (bar) bar.style.width = '0%';
  updatePlayStopButton(did, monitorStates[did]);
  if (!Object.values(monitorStates).some(s => s.active)) stopMonitorPolling();
}

function stopMonitorPolling(){ if (monitorPollTimer) { clearInterval(monitorPollTimer); monitorPollTimer = null; } }

function updateBar(did, st){
  const bar = $(`mon_bar_${did}`); if(!bar) return;
  if (!st || !st.active) { bar.style.width='0%'; return; }
  if (st.running) { bar.style.width='100%'; return; }
  const elapsed = Date.now() - (st.lastSeen || Date.now());
  const pct = Math.max(0, 100 - (elapsed / MONITOR_INACTIVITY_MS) * 100);
  bar.style.width = pct.toFixed(1) + '%';
}

function updatePlayStopButton(did, st){
  const btn = $(`mon_ps_${did}`); if (!btn) return;
  if (st && st.running) { btn.textContent='■ STOP'; btn.classList.add('stop'); btn.classList.remove('play'); }
  else { btn.textContent='▶ PLAY'; btn.classList.add('play'); btn.classList.remove('stop'); }
}

async function toggleBoardPlayback(did){
  const st = monitorStates[did] || {};
  if (st.running) {
    try {
      await api('/api/stop', { method:'POST', headers:JSONH, body:JSON.stringify({device_id:Number(did)}) });
      st.running = false; updatePlayStopButton(did, st);
      const info = $(`mon_info_${did}`); if (info) info.textContent='Fermato';
      updateBar(did, st);
    } catch (e) { alert('Errore fermando la board: ' + e.message); }
  } else {
    try {
      await api(`/api/devices/${did}/playlist/start`, { method:'POST' });
      st.running = true; updatePlayStopButton(did, st); pollMonitors();
    } catch (e) { alert('Impossibile avviare il palinsesto: ' + e.message); }
  }
}

async function pollMonitors(){
  const ids = Object.entries(monitorStates).filter(([_,s]) => s.active).map(([id]) => id);
  let stillActive = 0;
  for (const did of ids) {
    const st = monitorStates[did]; if (!st || !st.active) continue;
    try {
      const res = await api(`/api/devices/${did}/monitor`);
      if (!res.ok) {
        if (Date.now() - st.lastSeen > MONITOR_INACTIVITY_MS) { deactivateMonitor(did); continue; }
        st.running = false;
        updatePlayStopButton(did, st);
        startNoSignal(did, st, 'Nessun segnale');
        updateBar(did, st);
        stillActive++;
        continue;
      }

      st.lastSeen = Date.now();
      st.running = !!res.running;
      st.noSignal = false;
      updatePlayStopButton(did, st);

      const ov = res.overlay;
      st.ov = ov ? { ...ov, t0: Date.now() - ov.age * 1000, end: ov.left == null ? Infinity : Date.now() + ov.left * 1000 } : null;
      const ovFps = ov && ov.frames.length > 1 ? ov.fps : 0;
      if (st.rev !== res.rev || st.ovFps !== ovFps) {
        st.ovFps = ovFps;
        st.rev = res.rev; st.frames = res.frames; st.fps = res.fps || 8;
        st.width = res.width; st.height = res.height; st.color = res.color;
        st.palette = res.palette; st.rgb = res.rgb; st.k = 0;
        if (st.timer) { clearInterval(st.timer); st.timer = null; }
        const start = Date.now();
        const draw = () => {
          if (!st.frames || !st.frames.length || st.noSignal) return;
          if (ovFps) st.k = Math.floor((Date.now() - start) * st.fps / 1000) % st.frames.length;
          drawMonitorFrame(did, st);
          if (!ovFps) st.k = (st.k + 1) % st.frames.length;
        };
        draw();
        // Con un overlay (anche fermo) si ridisegna comunque, così sparisce quando finisce.
        const rate = Math.max(st.frames.length > 1 ? st.fps : 0, ovFps, ov ? 1 : 0);
        if (rate) st.timer = setInterval(draw, 1000 / rate);
      }

      const info = $(`mon_info_${did}`);
      if (info && st.frames) info.textContent = st.running ? `${st.frames.length} frame · ${st.fps} fps` : `In pausa`;
      updateBar(did, st);
      stillActive++;
    } catch (e) {
      if (Date.now() - st.lastSeen > MONITOR_INACTIVITY_MS) { deactivateMonitor(did); continue; }
      st.running = false;
      updatePlayStopButton(did, st);
      startNoSignal(did, st, 'Errore connessione');
      updateBar(did, st);
      stillActive++;
    }
  }
  if (stillActive === 0) stopMonitorPolling();
}

function drawMonitorNoise(did, st) {
  const cvs = $(`mon_cv_${did}`); if (!cvs) return;
  const ctx = cvs.getContext('2d');
  const W = st.width || 8, H = st.height || 8;
  const sc = cvs.width / W;

  ctx.fillStyle = '#0a0d12';
  ctx.fillRect(0, 0, cvs.width, cvs.height);

  const cx_off = sc / 2;
  const radius = sc * 0.38;

  for (let r = 0; r < H; r++) {
    for (let c = 0; c < W; c++) {
      // ~42% di probabilità che il singolo LED si accenda con intensità casuale
      const on = Math.random() > 0.58;
      let color = null;
      if (on) {
        const lum = Math.floor(70 + Math.random() * 185);
        color = `rgb(${lum},${lum},${Math.min(255, lum + 12)})`;
      }
      drawLED(ctx, c * sc + cx_off, r * sc + cx_off, radius, color, on);
    }
  }
}
function drawLED(ctx, cx, cy, radius, color, on) {
  // Glow esterno (solo se acceso): due aloni concentrici semitrasparenti
  if (on) {
    ctx.beginPath();
    ctx.arc(cx, cy, radius * 1.6, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.globalAlpha = 0.15;
    ctx.fill();

    ctx.beginPath();
    ctx.arc(cx, cy, radius * 1.25, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.globalAlpha = 0.35;
    ctx.fill();

    ctx.globalAlpha = 1;
  }

  // Corpo del LED
  ctx.beginPath();
  ctx.arc(cx, cy, radius, 0, Math.PI * 2);
  ctx.fillStyle = on ? color : '#0d1218';
  ctx.fill();

  // Bordo scuro (cupola)
  ctx.beginPath();
  ctx.arc(cx, cy, radius, 0, Math.PI * 2);
  ctx.strokeStyle = on ? 'rgba(0,0,0,0.45)' : 'rgba(0,0,0,0.55)';
  ctx.lineWidth = 1;
  ctx.stroke();

  // Highlight speculare (solo acceso)
  if (on) {
    ctx.beginPath();
    ctx.arc(cx - radius * 0.28, cy - radius * 0.28, radius * 0.32, 0, Math.PI * 2);
    ctx.fillStyle = 'rgba(255,255,255,0.65)';
    ctx.fill();
  }
}

function drawMonitorFrame(did, st) {
  const cvs = $(`mon_cv_${did}`); if (!cvs) return;
  const ctx = cvs.getContext('2d');
  const W = st.width, H = st.height;
  if (!W || !H || !st.frames) return;
  const sc = cvs.width / W;
  const rot = !!st.rotate;

  // Substrato scuro della matrice (non nero puro, così i LED spenti si vedono)
  ctx.fillStyle = '#0a0d12';
  ctx.fillRect(0, 0, cvs.width, cvs.height);

  const hex = st.frames[st.k % st.frames.length];
  if (!hex) return;

  const cx_off = sc / 2;
  const radius = sc * 0.38;      // ~76% del passo → gap visibile tra LED
  // Colore del LED in un frame codificato, null se spento
  const ledColor = (src, frame, r, c) => {
    if (src.color) {
      const v = parseInt(frame[r * W + c] || '0', 16);
      return v > 0 ? (src.palette && src.palette[v]) || '#39c98a' : null;
    }
    const byteVal = parseInt(frame.substr(r * (W / 8) * 2 + Math.floor(c / 8) * 2, 2), 16) || 0;
    const rgb = src.rgb || [0, 255, 102];
    return (byteVal >> (7 - c % 8)) & 1 ? `rgb(${rgb[0]},${rgb[1]},${rgb[2]})` : null;
  };
  // Overlay del palinsesto: sta sopra, i suoi pixel spenti sono trasparenti
  const now = Date.now(), ov = st.ov && now < st.ov.end ? st.ov : null;
  const top = ov && ov.frames[Math.max(0, Math.floor((now - ov.t0) * ov.fps / 1000)) % ov.frames.length];
  // Sulle board a un colore vale quello dell'elemento sotto, se non è lo schermo spento
  const ovSrc = ov && !ov.color && (st.rgb || []).some(v => v > 0) ? { ...ov, rgb: st.rgb } : ov;

  for (let r = 0; r < H; r++) {
    for (let c = 0; c < W; c++) {
      const x = rot ? (W - 1 - c) : c;
      const y = rot ? (H - 1 - r) : r;
      const color = (top && ledColor(ovSrc, top, r, c)) || ledColor(st, hex, r, c);

      drawLED(ctx, x * sc + cx_off, y * sc + cx_off, radius, color, color !== null);
    }
  }
}
async function openMonitorView(){ renderMonitorGrid(); $('monitorStatus').textContent=''; }

/* RIPRODUZIONE */
async function play(){
  const a=animations.find(x=>String(x.id)===$('anim').value);
  if(!a)return;
  if(!$('device').value){$('status').textContent='Seleziona una board.';return}
  const payload={animation_id:Number(a.id),device_id:Number($('device').value),
    fps:Number($('fps').value)||8,color:$('color').value,
    brightness:Number($('brightness').value)||100,
    rotate:$('rotate').checked,loop:$('loop').checked,use_palette:$('usePalette').checked};
  $('status').textContent='Connessione e avvio…'; $('play').disabled=true;
  try{
    const d=await api('/api/play',{method:'POST',headers:JSONH,body:JSON.stringify(payload)});
    $('status').textContent=`In riproduzione: ${d.frames} frame · ${d.width}×8 · ${d.fps} FPS · RGB ${d.rgb.join(', ')}`;
  }catch(e){$('status').textContent='Errore: '+e.message}
  finally{$('play').disabled=false}
}
async function stop(){
  try{await api('/api/stop',{method:'POST',headers:JSONH,body:JSON.stringify({device_id:Number($('device').value)||null})});$('status').textContent='Riproduzione arrestata.'}
  catch(e){$('status').textContent='Errore STOP: '+e.message}
}

/* ANTEPRIMA COMPATTA */
async function loadPreview(){
  const a=animations.find(x=>String(x.id)===$('anim').value); if(!a)return;
  try{
    const f=await api(`/api/animations/${a.id}/frames`);
    const pixels=f?.[0]?.pixels||[], w=Number(a.width)===32?32:8, box=$('preview');
    box.dataset.width=String(w); box.replaceChildren();
    for(let y=0;y<8;y++)for(let x=0;x<w;x++){
      const p=document.createElement('span');p.className='pixel';
      if(pixels[y]&&pixels[y][x])p.style.background=$('color').value;
      box.appendChild(p);
    }
    $('previewInfo').textContent=`Primo frame · ${w}×8`;
  }catch{$('previewInfo').textContent='Anteprima non disponibile'}
}

/* PALETTE */
let palette=[];
async function loadPalette(){
  try{palette=(await api('/api/settings')).palette;renderPalette()}
  catch(e){$('paletteStatus').textContent='Errore palette: '+e.message}
}
function renderPalette(){
  const g=$('paletteGrid');g.replaceChildren();
  palette.forEach((c,i)=>{
    const w=document.createElement('div');
    const l=document.createElement('span');l.className='muted';l.textContent=i===0?'0 (spento)':String(i);
    const inp=document.createElement('input');inp.type='color';inp.value=c;
    if(i===0)inp.disabled=true;else inp.oninput=()=>{palette[i]=inp.value};
    w.append(l,inp);g.appendChild(w);
  });
}
async function savePalette(){
  try{
    palette=(await api('/api/settings',{method:'PUT',headers:JSONH,body:JSON.stringify({palette})})).palette;
    renderPalette();$('paletteStatus').textContent='Palette salvata.';
  }catch(e){$('paletteStatus').textContent='Errore salvataggio: '+e.message}
}

/* MESSAGGI */
function renderMsgDoc(){
  fillSelect($('msgDevice'),devices,$('msgDevice').value);
  const name=devices.find(d=>String(d.id)===$('msgDevice').value)?.name||devices[0]?.name||'nome-board';
  $('msgDoc').textContent=`POST ${location.origin}/api/message
Content-Type: application/json

`+
    JSON.stringify({device:name,text:'Citofono!',duration:10,repeat:1,color:'#ff0000',brightness:100},null,2);
}
async function sendTestMessage(){
  const dev=$('msgDevice').value,text=$('msgText').value.trim();
  if(!dev){$('msgStatus').textContent='Scegli una board.';return}
  if(!text){$('msgStatus').textContent='Scrivi il testo.';return}
  try{
    const d=await api('/api/message',{method:'POST',headers:JSONH,body:JSON.stringify({device:Number(dev),text})});
    $('msgStatus').textContent=`Messaggio in coda per "${d.device}" (${d.duration} s, ${d.fps} fps; ${d.queued} in attesa).`;
    await loadMessageQueue();
  }catch(e){$('msgStatus').textContent='Errore: '+e.message}
}
async function loadMessageQueue(){
  const dev=$('msgDevice').value,box=$('msgQueueList');
  if(!dev){box.textContent='Seleziona una board.';return}
  try{
    const data=await api(`/api/devices/${dev}/messages`);box.replaceChildren();
    if(data.showing){const p=document.createElement('p');p.className='muted';p.textContent='In riproduzione: '+data.showing;box.appendChild(p)}
    if(!data.items.length){const p=document.createElement('p');p.className='muted';p.textContent='Nessun messaggio in attesa.';box.appendChild(p);$('msgQueueStatus').textContent=`Coda vuota · limite ${data.max}`;return}
    data.items.forEach(item=>{
      const row=document.createElement('div');row.className='plrow';
      const field=(label,el,cls)=>{const f=document.createElement('div');f.className='f '+cls;const l=document.createElement('label');l.textContent=label;f.append(l,el);row.appendChild(f)};
      const text=document.createElement('input');text.type='text';text.maxLength=200;text.value=item.text;field('TESTO',text,'anim');
      const fps=document.createElement('input');fps.type='number';fps.min=1;fps.max=30;fps.value=item.fps;field('FPS',fps,'num');
      const dur=document.createElement('input');dur.type='number';dur.min=1;dur.max=3600;dur.value=item.duration||'';dur.placeholder=String(item.duration_resolved);field('DURATA s',dur,'num');
      const rep=document.createElement('input');rep.type='number';rep.min=1;rep.max=20;rep.value=item.repeat;field('RIPETI',rep,'num');
      const color=document.createElement('input');color.type='color';color.value=item.color;field('COLORE',color,'pos');
      const save=document.createElement('button');save.type='button';save.className='small';save.textContent='Salva';save.onclick=async()=>{
        try{await api(`/api/devices/${dev}/messages/${item.index}`,{method:'PUT',headers:JSONH,body:JSON.stringify({text:text.value,duration:dur.value?Number(dur.value):null,repeat:Number(rep.value)||1,fps:Number(fps.value)||10,color:color.value,brightness:item.brightness||100,rotate:item.rotate})});$('msgQueueStatus').textContent='Messaggio aggiornato.';await loadMessageQueue()}
        catch(e){$('msgQueueStatus').textContent='Errore: '+e.message}
      };
      const del=document.createElement('button');del.type='button';del.className='small danger';del.textContent='✕';del.title='Elimina dalla coda';del.onclick=async()=>{try{await api(`/api/devices/${dev}/messages/${item.index}`,{method:'DELETE'});await loadMessageQueue()}catch(e){$('msgQueueStatus').textContent='Errore: '+e.message}};
      row.append(save,del);box.appendChild(row);
    });
    $('msgQueueStatus').textContent=`${data.items.length}/${data.max} messaggi in attesa`;
  }catch(e){$('msgQueueStatus').textContent='Errore caricamento coda: '+e.message}
}
async function clearMessageQueue(){
  const dev=$('msgDevice').value;if(!dev)return;
  if(!confirm('Svuotare tutti i messaggi ancora in attesa per questa board?'))return;
  try{const d=await api(`/api/devices/${dev}/messages`,{method:'DELETE'});$('msgQueueStatus').textContent=`Rimossi ${d.cleared} messaggi.`;await loadMessageQueue()}
  catch(e){$('msgQueueStatus').textContent='Errore: '+e.message}
}

/* NODI */
const SVGNS='http://www.w3.org/2000/svg';
const NG_ALIGN=[['left','Sinistra'],['center','Centro'],['right','Destra']];
const NG_DRAW_TYPES=['pixel','line','rect','gradient','bitmap','circle','polygon','arc','gauge','text','clock','subgraph','animation','algo','viewport','tr_from','tr_to'];
const NG_MOD_TYPES=['repeat','combine','color','move','rotate','scale','mirror','blink','trail','viewport','mix','if','for'];
const NG_VALUE_TYPES=['value','time','random','width','math','fmt','algo','external','ha','progress','if','for'];
const NG_EXTERNAL_TYPES=['external','ha'];   // valori che arrivano dal server (Input esterno, Home Assistant)
const NG_CALC_TYPES=['width','math','fmt','algo','if','for'];   // valori calcolati dal backend, non in JS
const NG_TYPES={
  pixel:{title:'Pixel',num:[['x','X',-256,256],['y','Y',-256,256]],bind:['x','y'],rep:true,color:true,def:{x:0,y:0,color:1,nx:1,ny:1,dx:1,dy:1}},
  line:{title:'Linea',num:[['x','X1',-256,256],['y','Y1',-256,256],['x2','X2',-256,256],['y2','Y2',-256,256],['th','Spessore',1,16]],bind:['x','y','x2','y2'],rep:true,color:true,def:{x:0,y:0,x2:7,y2:7,th:1,color:1,nx:1,ny:1,dx:4,dy:4}},
  rect:{title:'Rettangolo',num:[['x','X',-256,256],['y','Y',-256,256],['w','Largh.',0,256],['h','Alt.',0,256]],bind:['x','y','w','h'],rep:true,chk:[['fill','Pieno']],color:true,def:{x:0,y:0,w:4,h:4,fill:false,color:1,nx:1,ny:1,dx:4,dy:4}},
  gradient:{title:'Gradiente',num:[['x','X',-256,256],['y','Y',-256,256],['w','Largh.',1,256],['h','Alt.',1,256]],bind:['x','y','w','h'],sel:[['direction','Direzione',[['h','Orizzontale'],['v','Verticale']]]],rep:true,colors:['COLORE A','COLORE B'],def:{x:0,y:0,w:8,h:8,direction:'h',color_a:1,color_b:7,nx:1,ny:1,dx:8,dy:8}},
  bitmap:{title:'Bitmap 128x128',sel:[['modo','Colori',[['color','Colori della bitmap'],['mono','Monocromatico (colore del nodo)']]]],num:[['x','X',-256,256],['y','Y',-256,256],['scale','Scala',1,16]],bind:['x','y','scale'],color:true,def:{x:0,y:0,scale:1,w:8,h:8,frames:['0000000000000000000000000000000000000000000000000000000000000000'],color:1,modo:'color'}},
  circle:{title:'Cerchio / Ellisse',num:[['x','X',-256,256],['y','Y',-256,256],['r','Raggio X',0,256],['ry','Raggio Y (0 = uguale a X)',0,256]],bind:['x','y','r','ry'],chk:[['fill','Pieno']],color:true,def:{x:4,y:4,r:3,ry:0,fill:true,color:1}},
  arc:{title:'Arco / Settore',num:[['x','X',-256,256],['y','Y',-256,256],['r','Raggio',0,256],['rot','Inizio (°)',-3600,3600],['ang','Ampiezza (°)',0,360],['th','Spessore',1,64]],bind:['x','y','r','rot','ang','th'],chk:[['fill','Pieno (settore)']],color:true,def:{x:4,y:4,r:3,rot:0,ang:270,th:1,fill:false,color:1}},
  // Gauge: il riquadro X, Y, Largh., Alt. contiene il giro completo (perno al centro); float = porte con valori decimali.
  gauge:{title:'Gauge',sel:[['ind','Indicatore',[['line','Linea'],['arrow','Freccia'],['dot','Punto'],['tick','Tacca sul bordo'],['bar','Arco riempito']]]],num:[['x','X',-256,256],['y','Y',-256,256],['w','Largh.',1,256],['h','Alt.',1,256],['a0','Angolo iniziale (°)',-3600,3600],['a1','Angolo finale (°)',-3600,3600],['vmin','Minimo',-1000000,1000000],['vmax','Massimo',-1000000,1000000],['val','Valore corrente',-1000000,1000000],['len','Lunghezza indicatore (%)',0,100],['nth','Spessore indicatore',1,16],['th','Spessore arco',1,64]],bind:['x','y','w','h','a0','a1','vmin','vmax','val','len','nth','th'],float:['vmin','vmax','val'],chk:[['track','Mostra arco']],colors:['COLORE ARCO','COLORE INDICATORE'],def:{ind:'line',x:0,y:0,w:15,h:15,a0:-90,a1:90,vmin:0,vmax:100,val:50,len:60,nth:1,th:1,track:true,color_a:1,color_b:2}},
  polygon:{title:'Poligono / Stella',sel:[['forma','Forma',[['poly','Poligono'],['star','Stella']]]],num:[['x','X',-256,256],['y','Y',-256,256],['r','Raggio',0,256],['lati','Lati / punte',3,10],['rot','Rotazione (°)',-3600,3600],['ri','Rientro stella (%)',5,95]],bind:['x','y','r','lati','rot','ri'],chk:[['fill','Pieno']],color:true,def:{forma:'poly',x:4,y:4,r:3,lati:5,rot:0,ri:50,fill:false,color:1}},
  text:{title:'Testo',txt:[['text','Testo',120]],bind:['x','y','text'],sel:[['mode','Modo',[['static','Fisso'],['scroll','Scorre']]],['align','Allinea',NG_ALIGN],['font','Font',fontOptions]],num:[['x','X',-256,256],['y','Y',-256,256]],bind:['x','y','text'],color:true,def:{text:'CIAO',mode:'static',align:'center',x:0,y:1,color:1}},
  clock:{title:'Ora',sel:[['part','Parte',[['HH:MM','HH:MM'],['HH','Ore'],['MM','Minuti'],['SS','Secondi'],['HH:MM:SS','HH:MM:SS'],['alterna','Ore/minuti alternati']]],['font','Font',fontOptions],['align','Allinea',NG_ALIGN]],num:[['x','X',-256,256],['y','Y',-256,256]],bind:['x','y'],chk:[['blink','Due punti lampeggianti']],color:true,def:{part:'HH:MM',font:'5x7',align:'center',x:0,y:1,blink:true,color:1}},
  value:{title:'Valore',num:[['v','Valore',-1000000,1000000]],float:true,def:{v:0}},
  time:{title:'Tempo',sel:[['mode','Modo',[['linear','Cresce'],['pingpong','Avanti/indietro'],['sine','Sinusoide'],['once','Una volta (poi resta fermo)']]]],num:[['period','Periodo (s)',1,3600],['min','Min',-256,256],['max','Max',-256,256],['quantize','Passo',0,256],['delay','Ritardo (s, solo «Una volta»)',0,3600],['hold','Poi fermo per (s, solo «Una volta»)',0,3600]],def:{mode:'linear',period:4,min:0,max:31,quantize:1,delay:0,hold:0}},
  random:{title:'Casuale',num:[['min','Min',-256,256],['max','Max',-256,256],['step','Cambia ogni N frame',1,256],['quantize','Passo',0,256],['seed','Seed',0,99999]],def:{min:0,max:7,step:1,quantize:1,seed:1}},  
  ha:{title:'Home Assistant',sel:[['cred','Connessione',credentialOptions]],txt:[['entity','Entità',100],['attr','Attributo (facoltativo)',60],['map','Testo → numero (facoltativo)',300]],num:[['default','Valore predefinito',-1000000,1000000],['interval','Aggiorna ogni (s)',10,3600]],readout:true,unit:'',def:{cred:0,entity:'',attr:'',map:'',default:0,interval:60}},
  external:{title:'Input esterno',txt:[['key','Chiave globale',80]],num:[['default','Valore predefinito',-1000000,1000000],['timeout','Timeout (s, 0 = mai)',0,86400]],readout:true,unit:'',def:{key:'temperatura_sala',default:0,timeout:30}},
  animation:{title:'Animazione',sel:[['anim_id','Animazione PixelAnim',animationOptions],['modo','Colori',[['color','Colori della palette'],['mono','Monocromatico']]]],num:[['x','X',-256,256],['y','Y',-256,256],['hold','Rallenta ×',1,60]],bind:['x','y'],color:true,colorLabel:'COLORE (MONOCROMATICO)',def:{anim_id:0,anim_name:'',modo:'color',hold:1,x:0,y:0,color:1}},
  subgraph:{title:'Grafo',sel:[['graph_id','Grafo salvato',subgraphOptions],['size','Dimensione del grafo',[['8x8','8×8'],['16x8','16×8'],['32x8','32×8'],['8x16','8×16'],['16x16','16×16'],['32x16','32×16'],['32x32','32×32']]],['modo','Colori',[['color','Colori del grafo'],['mono','Monocromatico']]]],num:[['x','X',-256,256],['y','Y',-256,256]],bind:['x','y'],color:true,colorLabel:'COLORE (MONOCROMATICO)',def:{graph_id:0,graph_name:'',size:'8x8',modo:'color',x:0,y:0,color:1}},
  viewport:{title:'Viewport',num:[['x','X',-256,256],['y','Y',-256,256],['cw','Tela largh. (0 = auto)',0,512],['ch','Tela alt. (0 = auto)',0,256]],chk:[['free','Libero (anche X/Y negativi, fuori dai bordi)']],bind:['x','y'],ins:['in'],def:{x:0,y:0,cw:0,ch:0,free:true}},
  width:{title:'Larghezza',sel:[['misura','Misura',[['ink','Pixel accesi'],['box','Ingombro']]]],num:[['offset','Offset (px)',-256,256]],ins:['in'],readout:true,unit:'px',def:{misura:'ink',offset:0}},
  fmt:{title:'Formato (printf)',txt:[['fmt','Formato',120]],num:[['va','A',-1000000,1000000],['vb','B',-1000000,1000000],['vc','C',-1000000,1000000]],bind:['va','vb','vc'],float:true,readout:true,unit:'',def:{fmt:'%d:%02d',va:0,vb:0,vc:0}},
  math:{title:'Matematica',sel:[['op','Operazione',[['add','A + B'],['sub','A − B'],['mul','A × B'],['div','A ÷ B']]]],num:[['va','A',-1000000,1000000],['vb','B',-1000000,1000000]],bind:['va','vb'],float:true,readout:true,unit:'',def:{op:'add',va:0,vb:1}},
  repeat:{title:'Ripetizioni',sel:[['color_mode','Colore',[['override','Cambia colore'],['original','Mantieni colore']]]],num:[['x','X',-256,256],['y','Y',-256,256],['nx','N.x',1,32],['ny','N.y',1,32],['dx','Δx',-256,256],['dy','Δy',-256,256],['color_start','Colore iniz.',0,15],['color_step','Passo colore',-15,15]],bind:['x','y','dx','dy','nx','ny'],ins:['in'],def:{x:0,y:0,nx:3,ny:3,dx:8,dy:8,color_mode:'override',color_start:1,color_step:1}},
  // Se: grafica dall'ingresso «sì» o «no», e un numero (uscita verde chiaro) dal valore se vera o se falsa.
  if:{title:'Se (IF)',txt:[['cond','Condizione',200]],num:[['va','A',-1000000,1000000],['vb','B',-1000000,1000000],['vy','Valore se vera',-1000000,1000000],['vn','Valore se falsa',-1000000,1000000]],bind:['va','vb','vy','vn'],ins:['si','no'],float:true,def:{cond:'A > B',va:0,vb:0,vy:1,vn:0}},
  // Per: ridisegna l'ingresso per ogni valore di i (Da → A con Passo) e sovrappone i risultati; i esce dalla porta verde chiaro.
  for:{title:'Per (FOR)',num:[['inizio','Da',-1000000,1000000],['fine','A',-1000000,1000000],['passo','Passo',-1000000,1000000]],bind:['inizio','fine','passo'],ins:['in'],float:true,def:{inizio:0,fine:7,passo:1}},
  combine:{title:'Combina',sel:[['modo','Operazione',[['unione','Unione'],['sottrai','Sottrai'],['intersezione','Intersezione'],['xor','Xor']]]],ins:['a','b'],def:{modo:'sottrai'}},
  color:{title:'Colora',num:[['col','Colore',0,15]],bind:['col'],ins:['in'],def:{col:2}},
  move:{title:'Muovi',num:[['vx','Velocità X',-10,10],['vy','Velocità Y',-10,10],['x0','Offset X',-256,256],['y0','Offset Y',-256,256],['px','Periodo X',0,256],['py','Periodo Y',0,256]],sel:[['modo','Modo',[['ciclo','Ciclo'],['rimbalzo','Rimbalzo']]]],ins:['in'],def:{vx:1,vy:0,x0:0,y0:0,modo:'ciclo',px:0,py:0}},
  rotate:{title:'Ruota',num:[['a0','Angolo iniz.',0,360],['vel','Velocità',-30,30],['range','Ampiezza',0,360],['cx','Centro X',-256,256],['cy','Centro Y',-256,256]],sel:[['modo','Modo',[['continuo','Continuo'],['pendolo','Pendolo']]]],ins:['in'],def:{a0:0,vel:15,modo:'continuo',range:360,cx:4,cy:4}},
  scale:{title:'Scala',num:[['s0','Scala iniz.',0.1,5],['vel','Velocità',-1,1],['range','Ampiezza',0,5],['cx','Centro X',-256,256],['cy','Centro Y',-256,256]],sel:[['modo','Modo',[['rimbalzo','Rimbalzo'],['continuo','Continuo']]]],ins:['in'],def:{s0:0.5,vel:0.1,modo:'rimbalzo',range:1,cx:4,cy:4}},
  mirror:{title:'Specchia',num:[['cx','Centro X',-256,256],['cy','Centro Y',-256,256]],chk:[['h','Orizzontale'],['v','Verticale']],ins:['in'],def:{h:true,v:false,cx:4,cy:4}},
  blink:{title:'Lampeggia',num:[['on','Frame accesi',0,30],['off','Frame spenti',0,30],['fase','Fase',0,30]],ins:['in'],def:{on:1,off:1,fase:0}},
  trail:{title:'Scia',num:[['n','Ripetizioni',0,20],['passo','Distanza (frame)',1,20],['eco','Colore echi',0,15]],ins:['in'],def:{n:3,passo:1,eco:0}},
  // nodi disponibili solo nelle transizioni
  tr_from:{title:'Da (frame uscente)',num:[['x','X',-256,256],['y','Y',-256,256]],bind:['x','y'],def:{x:0,y:0}},
  tr_to:{title:'A (frame entrante)',num:[['x','X',-256,256],['y','Y',-256,256]],bind:['x','y'],def:{x:0,y:0}},
  progress:{title:'Progresso',sel:[['unit','Unità',[['w','Larghezza del display'],['h','Altezza del display'],['pct','Percentuale (0–100)'],['px','Pixel']]],['curve','Curva',[['linear','Lineare'],['in','Accelera'],['out','Rallenta'],['inout','Dolce']]]],num:[['da','Da (× unità)',-8,8],['a','A (× unità)',-8,8]],float:true,def:{unit:'w',curve:'linear',da:0,a:1}},
  mix:{title:'Mix',sel:[['modo','Modo',[['fade','Dissolvenza (colori)'],['dissolve','Dissolvenza a pixel'],['mask','Con maschera']]],['curve','Curva',[['linear','Lineare'],['in','Accelera'],['out','Rallenta'],['inout','Dolce']]]],num:[['seed','Seed',0,99999]],ins:['a','b','m'],def:{modo:'fade',curve:'linear',seed:1}}
};
const NG_TR_PATTERNS=[['checker','Scacchi'],['stripes','Righe'],['gradient','Gradiente'],['circle','Cerchio'],['fill','Pieno'],['blank','Spento']];
// Modelli di transizione: ingressi «Da» e «A», uscita = frame della transizione. Il Progresso va da 0 a 1 lungo la durata.
const NG_TR_PRESETS={
  fade:{name:'Dissolvenza',graph:{kind:'transition',duration:1.5,out:{x:760,y:70},
    nodes:[{id:'n1',type:'tr_from',x:30,y:30,params:{x:0,y:0}},{id:'n2',type:'tr_to',x:30,y:180,params:{x:0,y:0}},{id:'n3',type:'mix',x:330,y:90,params:{modo:'fade',curve:'linear',seed:1}}],
    links:[{from:'n1',to:'n3',to_port:'a'},{from:'n2',to:'n3',to_port:'b'},{from:'n3',to:'out'}]}},
  dissolve:{name:'Dissolvenza a pixel',graph:{kind:'transition',duration:1.5,out:{x:760,y:70},
    nodes:[{id:'n1',type:'tr_from',x:30,y:30,params:{x:0,y:0}},{id:'n2',type:'tr_to',x:30,y:180,params:{x:0,y:0}},{id:'n3',type:'mix',x:330,y:90,params:{modo:'dissolve',curve:'linear',seed:7}}],
    links:[{from:'n1',to:'n3',to_port:'a'},{from:'n2',to:'n3',to_port:'b'},{from:'n3',to:'out'}]}},
  wipe:{name:'Tendina da sinistra',graph:{kind:'transition',duration:1.2,out:{x:900,y:110},
    nodes:[{id:'n1',type:'tr_from',x:30,y:30,params:{x:0,y:0}},{id:'n2',type:'tr_to',x:30,y:180,params:{x:0,y:0}},
           {id:'n3',type:'progress',x:30,y:340,params:{unit:'w',curve:'linear',da:0,a:1}},
           {id:'n4',type:'rect',x:330,y:340,params:{x:0,y:0,w:4,h:64,fill:true,color:1,nx:1,ny:1,dx:4,dy:4}},
           {id:'n5',type:'mix',x:640,y:110,params:{modo:'mask',curve:'linear',seed:1}}],
    links:[{from:'n3',to:'n4',to_port:'w'},{from:'n1',to:'n5',to_port:'a'},{from:'n2',to:'n5',to_port:'b'},{from:'n4',to:'n5',to_port:'m'},{from:'n5',to:'out'}]}},
  push:{name:'Scorrimento verso sinistra',graph:{kind:'transition',duration:1.2,out:{x:900,y:110},
    nodes:[{id:'n1',type:'tr_from',x:330,y:30,params:{x:0,y:0}},{id:'n2',type:'tr_to',x:330,y:200,params:{x:0,y:0}},
           {id:'n3',type:'progress',x:30,y:30,params:{unit:'w',curve:'inout',da:0,a:-1}},
           {id:'n4',type:'progress',x:30,y:200,params:{unit:'w',curve:'inout',da:1,a:0}},
           {id:'n5',type:'combine',x:640,y:110,params:{modo:'unione'}}],
    links:[{from:'n3',to:'n1',to_port:'x'},{from:'n4',to:'n2',to_port:'x'},{from:'n1',to:'n5',to_port:'a'},{from:'n2',to:'n5',to_port:'b'},{from:'n5',to:'out'}]}}
};
const ALGO_EXAMPLES={
 "onda": {
  "name": "Onda sinusoidale",
  "code": "# Onda sinusoidale: un pixel per colonna\nfor x in range(W):\n    y = (H - 1) / 2 + (H / 2 - 0.5) * sin(2 * pi * (x / W - k / N))\n    pixel(x, round(y))\n"
 },
 "pioggia": {
  "name": "Pioggia",
  "code": "# Gocce che cadono (posizioni casuali ma ripetibili grazie al seed)\nif k == 0:\n    gocce = [[randint(0, W - 1), randint(0, H - 1), randint(1, 3) / 2] for _ in range(max(2, W // 2))]\nfor g in gocce:\n    pixel(g[0], g[1], 5)\n    pixel(g[0], g[1] - 1, 6)\n    g[1] += g[2]\n    if g[1] >= H + 1:\n        g[0] = randint(0, W - 1)\n        g[1] = 0\n"
 },
 "scanner": {
  "name": "Scanner",
  "code": "# Barra che va avanti e indietro (un ciclo completo in N frame)\ntri = 1 - abs(2 * k / N - 1)\nx = tri * (W - 1)\nrect(x - 1.5, 0, 4, H, 3)\nrect(x - 0.5, 0, 2, H, 2)\n"
 },
 "plasma": {
  "name": "Plasma a colori",
  "code": "# Plasma: ogni pixel prende un colore della palette (usa «Colori dello script»)\na = 2 * pi * k / N\nfor y in range(H):\n    for x in range(W):\n        v = sin(x / 2 + a) + sin(y / 2 + a) + sin((x + y) / 3 - a)\n        pixel(x, y, 1 + floor((v + 3) / 6 * 14.99))\n"
 },
 "life": {
  "name": "Game of Life",
  "code": "# Game of Life su griglia chiusa ad anello, con seme casuale\nif k == 0:\n    cell = [[1 if rand() < 0.35 else 0 for x in range(W)] for y in range(H)]\nelse:\n    new = [[0] * W for y in range(H)]\n    for y in range(H):\n        for x in range(W):\n            n = 0\n            for dy in (-1, 0, 1):\n                for dx in (-1, 0, 1):\n                    if dx or dy:\n                        n += cell[(y + dy) % H][(x + dx) % W]\n            new[y][x] = 1 if n == 3 or (n == 2 and cell[y][x]) else 0\n    cell = new\nfor y in range(H):\n    for x in range(W):\n        if cell[y][x]:\n            pixel(x, y)\n"
 }
};
NG_TYPES.algo={title:'Algoritmico',
  num:[['w','Largh.',1,64],['h','Alt.',1,64],['frames','Frame del ciclo',1,600],['in1','Ingresso in1',-1000000,1000000],['in2','Ingresso in2',-1000000,1000000],['x','X',-256,256],['y','Y',-256,256],['seed','Seed (casuali)',0,99999]],
  sel:[['modo','Colori',[['color','Colori dello script'],['mono','Monocromatico']]]],
  chk:[['keep','Non cancellare tra un frame e l\'altro']],
  bind:['x','y','in1','in2'],color:true,colorLabel:'COLORE (PREDEFINITO DI pixel())',script:true,
  def:{w:8,h:8,frames:32,in1:0,in2:0,x:0,y:0,seed:1,modo:'color',keep:false,color:1,script:ALGO_EXAMPLES.onda.code}};

let transitions=[];
let archivedGraphs=[];                   // grafi e transizioni archiviati: solo nel menu Archivio dell'editor
let graphs=[], ng={id:null,name:'Nuovo grafo',graph:null,dirty:false};
let ngAlgoErr={}, algoEditId=null;
let ngFrames=[],ngW=8,ngH=8,ngPal=[],ngK=0,ngLoop=null,ngPrevT=null,ngMinute=null,ngSecLoop=null;
let ngTickerHandle=null, ngTimeOrigin=0, ngCycleSec=0;
let ngPaused=false, ngFpsCur=8;   // riproduzione ferma sul cursore; FPS con cui sono stati calcolati i frame in ngFrames
let ngExternalPoll=null, ngExternalRevision=-1, ngExternalSignature=null, ngExternalSpecs=[], ngExternalPollBusy=false;
let ngVals={};
function valueAt(id){const a=ngVals[id];return a&&a.length?a[ngK%a.length]:undefined}
function fmtVal(v){if(typeof v==='string')return v===''?'«»':v.length>28?v.slice(0,27)+'…':v;return Number.isInteger(v)?String(v):String(Math.round(v*100)/100)}
function readoutText(id,unit){const v=valueAt(id);return (v===undefined?'—':fmtVal(v))+(unit?' '+unit:'')}
// Campi con valori decimali: tutti quelli del nodo (float:true) oppure solo le porte elencate (float:[...]).
function isFloatPort(type,port){const f=NG_TYPES[type]?.float;return Array.isArray(f)?f.includes(port):!!f}
function bindShown(v,isFloat){return typeof v==='string'?v:isFloat?v:Math.floor(v+0.5)}
let ngZTop=10;
let ngSel=new Set();                 // nodi selezionati nell'editor ('out' = nodo Uscita)

// Coordinate dei nodi: X da -NG_OX a NG_CW, Y da -NG_OY a NG_CH (l'origine non è più l'angolo in alto a sinistra:
// c'è spazio anche sopra e a sinistra). Nell'elemento #ngInner un nodo sta a (x+NG_OX, y+NG_OY).
const NG_CW=6000, NG_CH=4000, NG_OX=3000, NG_OY=2000, NG_ZOOM_MIN=0.1, NG_ZOOM_MAX=3, NG_GRID=40;
$('ngInner').style.width=(NG_CW+NG_OX)+'px'; $('ngInner').style.height=(NG_CH+NG_OY)+'px';
let ngTx=0, ngTy=0, ngScale=1;

function applyNgTransform(){
  $('ngInner').style.transform=`translate(${ngTx-NG_OX*ngScale}px, ${ngTy-NG_OY*ngScale}px) scale(${ngScale})`;
  // sfondo a punti che segue zoom e spostamento: un punto ogni NG_GRID px del canvas,
  // più marcato ogni 5; quelli piccoli spariscono quando lo zoom li renderebbe troppo fitti
  const minor=NG_GRID*ngScale, major=minor*5, img=[], size=[], pos=[];
  img.push('radial-gradient(circle, #5d7390 1.6px, transparent 2.2px)'); size.push(`${major}px ${major}px`); pos.push(`${ngTx-major/2}px ${ngTy-major/2}px`);
  if(minor>=12){ img.push('radial-gradient(circle, #34465c 1px, transparent 1.6px)'); size.push(`${minor}px ${minor}px`); pos.push(`${ngTx-minor/2}px ${ngTy-minor/2}px`); }
  const w=$('ngWrap'); w.style.backgroundImage=img.join(','); w.style.backgroundSize=size.join(','); w.style.backgroundPosition=pos.join(',');
}
function clampPan(){
  const wrap=$('ngWrap'), W=wrap.clientWidth, H=wrap.clientHeight;
  const CW=NG_CW*ngScale, CH=NG_CH*ngScale, M=100;
  ngTx=Math.min(M+NG_OX*ngScale, Math.max(W-CW-M, ngTx));
  ngTy=Math.min(M+NG_OY*ngScale, Math.max(H-CH-M, ngTy));
}
function zoomAt(clientX, clientY, factor){
  const wrap=$('ngWrap'), rect=wrap.getBoundingClientRect();
  const px=clientX-rect.left, py=clientY-rect.top;
  const wx=(px-ngTx)/ngScale, wy=(py-ngTy)/ngScale;
  ngScale=Math.max(NG_ZOOM_MIN, Math.min(NG_ZOOM_MAX, ngScale*factor));
  ngTx=px-wx*ngScale; ngTy=py-wy*ngScale;
  applyNgTransform();
}
function fitView(){
  const wrap=$('ngWrap'), W=wrap.clientWidth, H=wrap.clientHeight;
  if(!ng.graph||!ng.graph.nodes){ngTx=0;ngTy=0;ngScale=1;applyNgTransform();return}
  let minX=Infinity,minY=Infinity,maxX=-Infinity,maxY=-Infinity;
  for(const n of ng.graph.nodes){
    minX=Math.min(minX,n.x); minY=Math.min(minY,n.y);
    maxX=Math.max(maxX,n.x+260); maxY=Math.max(maxY,n.y+260);
  }
  if(ng.graph.out){
    minX=Math.min(minX,ng.graph.out.x); minY=Math.min(minY,ng.graph.out.y);
    maxX=Math.max(maxX,ng.graph.out.x+260); maxY=Math.max(maxY,ng.graph.out.y+260);
  }
  if(!isFinite(minX)){ngTx=0;ngTy=0;ngScale=1;applyNgTransform();return}
  const pad=30;
  const contentW=(maxX-minX)+pad*2, contentH=(maxY-minY)+pad*2;
  ngScale=Math.max(0.3, Math.min(1, Math.min(W/contentW, H/contentH)));
  ngTx=(W-contentW*ngScale)/2-(minX-pad)*ngScale;
  ngTy=(H-contentH*ngScale)/2-(minY-pad)*ngScale;
  applyNgTransform();
}

$('ngWrap').addEventListener('wheel',e=>{
  if($('nodesView').classList.contains('hidden'))return;
  const t=e.target;
  if(t && (t.tagName==='INPUT'||t.tagName==='SELECT'||t.tagName==='TEXTAREA'||t.tagName==='BUTTON'||t.isContentEditable))return;
  e.preventDefault();
  zoomAt(e.clientX, e.clientY, e.deltaY<0?1.1:1/1.1);
},{passive:false});

$('ngWrap').addEventListener('pointerdown',e=>{
  if($('nodesView').classList.contains('hidden'))return;
  if(e.pointerType==='mouse' && e.button!==0)return;
  if(e.target.closest && e.target.closest('.node'))return;
  if(e.shiftKey||e.ctrlKey||e.metaKey){ startMarquee(e); return; }
  e.preventDefault();
  const sx=e.clientX, sy=e.clientY, ox=ngTx, oy=ngTy;
  let moved=false;
  $('ngWrap').classList.add('panning');
  const move=ev=>{
    if(Math.abs(ev.clientX-sx)+Math.abs(ev.clientY-sy)>3) moved=true;
    ngTx=ox+(ev.clientX-sx); ngTy=oy+(ev.clientY-sy); clampPan(); applyNgTransform();
  };
  const up=()=>{
    if(!moved && ngSel.size) setSelection([]);
    document.removeEventListener('pointermove',move);
    document.removeEventListener('pointerup',up);
    document.removeEventListener('pointercancel',up);
    $('ngWrap').classList.remove('panning');
  };
  document.addEventListener('pointermove',move);
  document.addEventListener('pointerup',up);
  document.addEventListener('pointercancel',up);
});

document.addEventListener('wheel', e=>{
  const t=e.target;
  if(!t || t.tagName!=='INPUT' || t.type!=='number')return;
  e.preventDefault(); e.stopPropagation();
  if(t.readOnly)return;
  const step=parseFloat(t.step)||1;
  const min=t.min!==''?parseFloat(t.min):-Infinity;
  const max=t.max!==''?parseFloat(t.max):Infinity;
  let v=parseFloat(t.value); if(isNaN(v))v=0;
  v+=e.deltaY<0?step:-step;
  v=Math.max(min,Math.min(max,v));
  if(t.value!==String(v)){ t.value=v; if(t.onchange)t.onchange(); }
},{passive:false,capture:true});

/* Eval JS per binding live.
   - time: t_sec su period.
   - random: usa il frame k = floor(t_sec * fps). Il ciclo visivo è step*4 secondi
     (coerente con il backend: cycle = max(16, step*fps*4) frame). */
function evalValueJS(n, tSec, fps, width=8, height=8){
  const p = n.params || {};
  const _pi = (k,lo,hi,def) => {
    let v = parseInt(p[k],10);
    if(isNaN(v)) v = def;
    return Math.max(lo, Math.min(hi, v));
  };
  if(n.type === 'value'){
    if(kfOf(n).length) return kfEval(kfOf(n), ngK/ngFpsCur);   // keyframe: segue il frame mostrato nell'anteprima
    const v = parseFloat(p.v);
    return Number.isFinite(v) ? Math.max(-1e6, Math.min(1e6, v)) : 0;
  }
  if(n.type === 'random'){
    const f = Math.max(1, fps || 8);
    const step = Math.max(1, _pi('step', 1, 256, 1));
    const cycle_sec = step * 4;
    const t_mod = tSec % cycle_sec;
    const k = Math.floor(t_mod * f);
    const step_idx = Math.floor(k / step);
    const seed = _pi('seed',0,99999,1);
    const lo = _pi('min',-256,256,0), hi = _pi('max',-256,256,31);
    const minV = Math.min(lo,hi), maxV = Math.max(lo,hi);
    // FNV-1a 32-bit identico al backend
    const s = `${seed}:${step_idx}`;
    let h = 2166136261;
    for (let i = 0; i < s.length; i++) {
      h = Math.imul((h ^ s.charCodeAt(i)) >>> 0, 16777619) >>> 0;
    }
    let v = minV + (h % (maxV - minV + 1));
    const q = _pi('quantize',0,256,1);
    if (q > 0) v = Math.round(v/q)*q;
    return v;
  }
  const period = Math.max(1, _pi('period',1,3600,4));
  const mode = p.mode || 'linear';
  let v01;
  if(mode==='once'){
    // come nel backend: dopo il ritardo va da min a max in un periodo, poi resta fermo (si riparte a ogni ciclo del grafo)
    const tc = ngCycleSec>0 ? tSec%ngCycleSec : tSec;
    const delay = Math.max(0, Math.min(3600, parseFloat(p.delay)||0));
    v01 = Math.max(0, Math.min(1, (tc-delay)/period));
  }else{
    const phase = ((parseFloat(p.phase)||0)%1+1)%1;
    v01 = ((tSec/period)+phase)%1;
  }
  if(mode==='pingpong') v01 = v01<0.5 ? v01*2 : 2-v01*2;
  else if(mode==='sine') v01 = 0.5 - 0.5*Math.cos(2*Math.PI*v01);
  const lo=_pi('min',-256,256,0), hi=_pi('max',-256,256,31);
  const q=_pi('quantize',0,256,1);
  let v = lo + (hi-lo)*v01;
  if(q>0) v = Math.round(v/q)*q;
  return Math.round(v);
}

function updateBindInputs(t){
  if(!ng.graph) return;
  const fps = Math.min(30, Math.max(1, Number($('ngFps').value) || 8));
  const [w,h] = $('ngSize').value.split('x').map(Number);
  const valueNodes={};
  for(const n of ng.graph.nodes) if(NG_VALUE_TYPES.includes(n.type)) valueNodes[n.id]=n;
  const values={};
  for(const id in valueNodes){
    if(valueNodes[id].type==='algo'){values[id+'.1']=valueAt(id+'.1');values[id+'.2']=valueAt(id+'.2')}
    else if(valueNodes[id].type==='if')values[id+'.v']=valueAt(id+'.v');
    else if(valueNodes[id].type==='for')values[id+'.i']=valueAt(id+'.i');
    else values[id]=(NG_CALC_TYPES.includes(valueNodes[id].type)||NG_EXTERNAL_TYPES.includes(valueNodes[id].type))?valueAt(id):evalValueJS(valueNodes[id], t, fps, w, h);
  }
  document.querySelectorAll('#ngInner input[data-bind]').forEach(inp=>{
    const vid=inp.dataset.bind;
    if(values[vid]!==undefined){
      let shown;
      if(inp.dataset.port==='text'){
        const v=values[vid];shown=Number.isFinite(Number(v))?(Number.isInteger(Number(v))?String(Number(v)):String(Math.round(Number(v)*100)/100)):String(v);
      }else shown=bindShown(values[vid], !!inp.dataset.float);
      if(inp.value!==String(shown)) inp.value=shown;
    }
  });
  document.querySelectorAll('#ngInner [data-cond]').forEach(el=>{
    const c=valueAt(el.dataset.cond+'.c'),txt=c===undefined?'—':c?'✓ vera → sì':'✗ falsa → no';
    if(el.textContent!==txt){el.textContent=txt;el.classList.toggle('on',!!c)}
  });
  document.querySelectorAll('#ngInner .wval[data-wid], #ngInner .hdval[data-wid]').forEach(el=>{
    const txt=readoutText(el.dataset.wid, el.dataset.unit);
    if(el.textContent!==txt) el.textContent=txt;
  });
}

function updateRangeIndicators(t_real){
  if(!ng.graph) return;
  const cycle = ngCycleSec > 0 ? ngCycleSec : 0;
  const t_sec = cycle > 0 ? (t_real % cycle) : t_real;
  document.querySelectorAll('#ngInner .node[data-id]').forEach(el=>{
    const id = el.dataset.id;
    const n = ng.graph.nodes.find(x => x.id === id);
    if(!n) return;
    const p = n.params || {};
    const rf = Number(p.range_from) || 0;
    const rt = Number(p.range_to) || 0;
    if(rf===0 && rt===0){ el.classList.remove('range-off'); return; }
    const active = (rf===0 || t_sec >= rf) && (rt===0 || t_sec <= rt);
    el.classList.toggle('range-off', !active);
  });
}

function startTick(){
  stopTick();
  if(!ngTimeOrigin || ngTimeOrigin<=0) ngTimeOrigin=performance.now();
  const step=()=>{
    if($('nodesView').classList.contains('hidden')){ngTickerHandle=null;return}
    const t=ngPaused ? ngK/ngFpsCur : (performance.now()-ngTimeOrigin)/1000;
    updateBindInputs(t);
    updateRangeIndicators(t);
    ngTickerHandle=requestAnimationFrame(step);
  };
  ngTickerHandle=requestAnimationFrame(step);
}
function stopTick(){ if(ngTickerHandle){cancelAnimationFrame(ngTickerHandle);ngTickerHandle=null} }

async function loadGraphs(){
  let all=[];
  try{all=await api('/api/graphs')}catch{all=[]}
  archivedGraphs=all.filter(g=>g.archived);
  all=all.filter(g=>!g.archived);
  graphs=all.filter(g=>g.kind!=='transition');          // i selettori di grafi (nodo Grafo, palinsesto) non mostrano le transizioni
  transitions=all.filter(g=>g.kind==='transition');
  fillGraphSelect();
}
function anyGraph(id){return [...graphs,...transitions,...archivedGraphs].find(g=>Number(g.id)===Number(id))}
// Voce di un selettore per un grafo in uso che non è tra quelli proposti: archiviato oppure eliminato.
function missingGraphLabel(id,name='',lost='non trovato'){
  const g=archivedGraphs.find(x=>Number(x.id)===Number(id));
  return g?`${g.name} (archiviato)`:`${name||'#'+id} (${lost})`;
}
function fillGraphSelect(){
  const s=$('ngSelect');s.replaceChildren();
  const o=document.createElement('option');o.value='';o.textContent='(nuovo grafo)';s.appendChild(o);
  const group=(label,list)=>{
    if(!list.length)return;
    const og=document.createElement('optgroup');og.label=label;
    list.forEach(g=>{const x=document.createElement('option');x.value=g.id;x.textContent=g.name;x.dataset.noTranslate='1';og.appendChild(x)});
    s.appendChild(og);
  };
  if(transitions.length){group('Grafi',graphs);group('Transizioni',transitions)}
  else graphs.forEach(g=>{const x=document.createElement('option');x.value=g.id;x.textContent=g.name;x.dataset.noTranslate='1';s.appendChild(x)});
  group('Archivio',archivedGraphs);
  s.value=ng.id?String(ng.id):'';
  updatePickLabel();
}
/* Menu dei grafi: ricerca (anche per parole, senza accenti), recenti in cima, data dell'ultima modifica.
   Il <select id="ngSelect"> nascosto resta la fonte del valore usata da selectGraph(). */
const NG_RECENT_KEY='pixelanim.ngRecent';
let ngPickIdx=0, ngPickItems=[], ngPickArch=false;   // ngPickArch: il menu aperto è l'Archivio
function ngRecentIds(){ try{ return (JSON.parse(localStorage.getItem(NG_RECENT_KEY))||[]).map(Number).filter(Boolean); }catch{ return []; } }
function ngPushRecent(id){
  if(!id) return;
  const list=[Number(id),...ngRecentIds().filter(x=>x!==Number(id))].slice(0,8);
  localStorage.setItem(NG_RECENT_KEY,JSON.stringify(list));
}
function updatePickLabel(){
  const lbl=$('ngPickLabel'); if(!lbl) return;
  const g=ng.id?anyGraph(ng.id):null;
  $('ngArchCount').textContent=archivedGraphs.length?` (${archivedGraphs.length})`:'';
  if(g){ lbl.textContent=(g.archived?'🗄 ':'')+g.name; lbl.dataset.noTranslate='1'; }
  else { delete lbl.dataset.noTranslate; lbl.textContent=ng.id?(ng.name||'#'+ng.id):'(nuovo grafo)'; }
}
function ngNorm(v){ return String(v||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase(); }
function ngShortDate(v){
  const m=String(v||'').match(/^(\d{4})-(\d{2})-(\d{2})/);
  return m?`${m[3]}/${m[2]}/${m[1].slice(2)}`:'';
}
function renderPickList(){
  const list=$('ngPickList'); list.replaceChildren(); ngPickItems=[];
  const words=ngNorm($('ngPickSearch').value).split(/\s+/).filter(Boolean);
  const match=g=>words.every(w=>ngNorm(g.name).includes(w));
  const all=[...graphs,...transitions];
  const section=(title,items)=>{
    if(!items.length) return;
    const h=document.createElement('h4'); h.textContent=title; list.appendChild(h);
    for(const g of items){
      const b=document.createElement('button'); b.type='button'; b.className='ng-pick-item'; b.setAttribute('role','option');
      if(g.id && g.id===ng.id) b.classList.add('current');
      const nm=document.createElement('span'); nm.className='nm'; nm.textContent=g.name;
      if(g.id) nm.dataset.noTranslate='1';
      const dt=document.createElement('span'); dt.className='dt'; dt.textContent=g.id?ngShortDate(g.updated_at):'';
      b.append(nm,dt);
      const row=document.createElement('div'); row.className='ng-pick-row'; row.appendChild(b);
      if(g.id){
        const a=document.createElement('button'); a.type='button'; a.className='ng-pick-arch';
        a.textContent=g.archived?'↩':'🗄';
        a.title=g.archived?'Ripristina: torna nel menu dei grafi e nei palinsesti':"Archivia: sparisce dai menu e si ritrova nell'Archivio";
        a.setAttribute('aria-label',g.archived?'Ripristina':'Archivia');
        a.onclick=()=>setArchived(g,!g.archived);
        row.appendChild(a);
      }
      const idx=ngPickItems.length;
      b.onmouseenter=()=>setPickActive(idx,false);
      b.onclick=()=>choosePick(g.id);
      ngPickItems.push({el:b,id:g.id});
      list.appendChild(row);
    }
  };
  if(!words.length&&!ngPickArch){
    section('Nuovo',[{id:'',name:'＋ Nuovo grafo'}]);
    const byId=new Map(all.map(g=>[g.id,g]));
    section('Recenti',ngRecentIds().map(id=>byId.get(id)).filter(g=>g && g.id!==ng.id).slice(0,5));
  }
  const byName=(a,b)=>a.name.localeCompare(b.name,undefined,{sensitivity:'base',numeric:true});
  const gs=(ngPickArch?archivedGraphs.filter(g=>g.kind!=='transition'):graphs).filter(match).sort(byName);
  const ts=(ngPickArch?archivedGraphs.filter(g=>g.kind==='transition'):transitions).filter(match).sort(byName);
  section(`Grafi (${gs.length})`,gs);
  section(`Transizioni (${ts.length})`,ts);
  if(!ngPickItems.length){ const d=document.createElement('div'); d.className='ng-pick-empty'; d.textContent=ngPickArch&&!archivedGraphs.length?'Archivio vuoto: archivia un grafo con 🗄 nel menu dei grafi.':'Nessun grafo trovato.'; list.appendChild(d); }
  setPickActive(0,true);
}
function setPickActive(i,scroll=true){
  if(!ngPickItems.length) return;
  ngPickIdx=Math.max(0,Math.min(ngPickItems.length-1,i));
  ngPickItems.forEach((it,k)=>it.el.classList.toggle('active',k===ngPickIdx));
  if(scroll) ngPickItems[ngPickIdx].el.scrollIntoView({block:'nearest'});
}
async function setArchived(g,on){
  try{
    await api(`/api/graphs/${g.id}/archive`,{method:'PUT',headers:JSONH,body:JSON.stringify({archived:on})});
    await loadGraphs();
    // Il menu resta aperto nello stesso punto, per archiviarne più di uno di fila.
    if(!$('ngPickPop').classList.contains('hidden')){
      const list=$('ngPickList'),top=list.scrollTop,idx=ngPickIdx;
      renderPickList(); setPickActive(idx,false); list.scrollTop=top; $('ngPickSearch').focus({preventScroll:true});
    }
    if(ng.graph?.nodes.some(n=>n.type==='subgraph')) renderNodes();      // elenco del nodo Grafo
    if(trMode()) fillTrSources();
    ngStatus(on?'Grafo archiviato.':'Grafo ripristinato.');
  }catch(e){ngStatus('Errore: '+e.message)}
}
function pickBtn(){ return $(ngPickArch?'ngArchBtn':'ngPickBtn'); }
function openPick(arch=false){
  closePick(); ngPickArch=arch;
  const pop=$('ngPickPop'),btn=pickBtn();
  pop.classList.remove('hidden'); btn.setAttribute('aria-expanded','true');
  // sotto il bottone premuto, senza uscire dal bordo destro della finestra
  const room=document.documentElement.clientWidth-pop.parentElement.getBoundingClientRect().left-pop.offsetWidth-8;
  pop.style.left=Math.min(btn.offsetLeft,Math.max(0,room))+'px';
  $('ngPickSearch').value=''; renderPickList(); $('ngPickSearch').focus();
}
function closePick(){ $('ngPickPop').classList.add('hidden'); pickBtn().setAttribute('aria-expanded','false'); }
function choosePick(id){
  closePick();
  if(String(id)===String(ng.id||'')) return;
  $('ngSelect').value=id?String(id):'';
  selectGraph();
}
for(const [id,arch] of [['ngPickBtn',false],['ngArchBtn',true]])
  $(id).onclick=()=>{ $('ngPickPop').classList.contains('hidden')||ngPickArch!==arch ? openPick(arch) : closePick(); };
$('ngPickSearch').addEventListener('input',renderPickList);
$('ngPickSearch').addEventListener('keydown',e=>{
  if(e.key==='ArrowDown'){ e.preventDefault(); setPickActive(ngPickIdx+1); }
  else if(e.key==='ArrowUp'){ e.preventDefault(); setPickActive(ngPickIdx-1); }
  else if(e.key==='Enter'){ e.preventDefault(); const it=ngPickItems[ngPickIdx]; if(it) choosePick(it.id); }
  else if(e.key==='Escape'){ e.preventDefault(); e.stopPropagation(); closePick(); pickBtn().focus(); }
});
document.addEventListener('pointerdown',e=>{ if(!e.target.closest?.('.ng-picker')) closePick(); });
function defaultGraph(){
  return {nodes:[{id:'n1',type:'text',x:30,y:30,params:{...NG_TYPES.text.def}}],links:[{from:'n1',to:'out'}],out:{x:620,y:30}};
}
// Misure dell'anteprima salvate con il grafo (graph.size): si riprendono all'apertura, ma restano libere.
// Cambiarle non conta come modifica: vengono scritte solo quando si salva o si esporta.
function graphWithSize(){return {...ng.graph,size:$('ngSize').value}}
function applyGraphSize(graph){const s=$('ngSize');if([...s.options].some(o=>o.value===graph.size))s.value=graph.size}
function setGraph(id,name,graph){
  applyGraphSize(graph);
  graph.out=graph.out||{x:620,y:30};graph.links=graph.links||[];
  ng={id,name,graph,dirty:false};ngHistReset();ngVals={};ngAlgoErr={};ngPal=[];ngSel=new Set();
  ngTimeOrigin=performance.now(); ngCycleSec=0; ngPaused=false; ngK=0;
  tlMenuClose?.();
  ngPushRecent(id);
  $('ngName').value=name;$('ngDirty').textContent='';fillGraphSelect();renderNodes();applyKindUI();renderGraphPalette();schedulePreview();
}
function ngStatus(t){$('ngStatus').textContent=t}
function ngChanged(){ng.dirty=true;$('ngDirty').textContent='● modifiche non salvate';schedulePreview();ngHistTouch()}
function ngDirtyOnly(){ng.dirty=true;$('ngDirty').textContent='● modifiche non salvate';ngHistTouch()}   // solo aspetto: l'anteprima non cambia
/* Annulla/Ripristina del grafo (Ctrl+Z / Ctrl+Y): istantanee JSON dell'intero grafo.
   Le modifiche ravvicinate (digitazione, trascinamenti) diventano un solo passo. */
const NG_HIST_MAX=100, NG_HIST_MS=400;
const ngHist={undo:[],redo:[],cur:null,timer:null,busy:false};
function ngHistReset(){clearTimeout(ngHist.timer);ngHist.timer=null;ngHist.undo=[];ngHist.redo=[];ngHist.cur=ng.graph?JSON.stringify(ng.graph):null}
function ngHistTouch(){if(ngHist.busy||!ng.graph)return;clearTimeout(ngHist.timer);ngHist.timer=setTimeout(ngHistCommit,NG_HIST_MS)}
function ngHistCommit(){
  clearTimeout(ngHist.timer);ngHist.timer=null;if(!ng.graph)return;
  const now=JSON.stringify(ng.graph);if(now===ngHist.cur)return;
  if(ngHist.cur!==null){ngHist.undo.push(ngHist.cur);if(ngHist.undo.length>NG_HIST_MAX)ngHist.undo.shift()}
  ngHist.redo=[];ngHist.cur=now;
}
function ngHistApply(json){
  // Riusa gli oggetti dei nodi con lo stesso id: così l'editor pixel art conserva lucchetto e cronologia propria.
  const g=JSON.parse(json),old=new Map(ng.graph.nodes.map(n=>[n.id,n]));
  g.nodes=g.nodes.map(n=>{const o=old.get(n.id);if(!o)return n;Object.keys(o).forEach(k=>delete o[k]);return Object.assign(o,n)});
  Object.keys(ng.graph).forEach(k=>delete ng.graph[k]);Object.assign(ng.graph,g);
  ngSel=new Set([...ngSel].filter(id=>id==='out'||ng.graph.nodes.some(n=>n.id===id)));
  ngHist.busy=true;
  try{renderNodes();renderGraphPalette();ngChanged()}finally{ngHist.busy=false}
}
function ngUndo(){
  ngHistCommit();if(!ngHist.undo.length){ngStatus('Niente da annullare.');return}
  ngHist.redo.push(ngHist.cur);ngHist.cur=ngHist.undo.pop();ngHistApply(ngHist.cur);
  ngStatus(`Annullato · ${ngHist.undo.length} passi indietro disponibili`);
}
function ngRedo(){
  ngHistCommit();if(!ngHist.redo.length){ngStatus('Niente da ripristinare.');return}
  ngHist.undo.push(ngHist.cur);ngHist.cur=ngHist.redo.pop();ngHistApply(ngHist.cur);
  ngStatus(`Ripristinato · ${ngHist.redo.length} passi avanti disponibili`);
}
/* Home Assistant: connessioni (dalle Credenziali), suggerimenti delle entità e stato dell'ultima lettura */
let credentials=[], credTypes={}, ngHaStatus={};
async function loadCredentials(){
  try{const d=await api('/api/credentials');credentials=d.credentials||[];credTypes=d.types||{}}
  catch(e){credentials=[]}
  return credentials;
}
function credentialOptions(n){
  const cur=Number(n.params.cred)||0;
  const list=credentials.filter(c=>c.type==='homeassistant').map(c=>[c.id,c.name]);
  const opts=[[0,'— scegli una connessione —'],...list];
  if(cur>0&&!list.some(([id])=>id===cur))opts.push([cur,'#'+cur+' (non trovata)']);
  return opts;
}
const haEntCache={};
function haEntities(credId){
  credId=Number(credId)||0;if(!credId)return Promise.resolve([]);
  const c=haEntCache[credId];
  if(c&&Date.now()-c.t<60000)return c.p;
  const p=api(`/api/credentials/${credId}/ha/entities`).then(d=>d.entities||[]).catch(e=>{delete haEntCache[credId];ngStatus('Home Assistant: '+e.message);return []});
  haEntCache[credId]={t:Date.now(),p};return p;
}
function haFieldSetup(n,k,i,f){
  i.spellcheck=false;i.autocomplete='off';i.autocapitalize='off';i.dataset.noTranslate='1';
  if(k==='entity'||k==='attr'){
    const dl=document.createElement('datalist');dl.id=`ngHa-${k}-${n.id}`;i.setAttribute('list',dl.id);f.appendChild(dl);
    i.placeholder=k==='entity'?'sensor.temperatura_esterna':'vuoto = stato dell’entità';
    i.addEventListener('focus',async()=>{
      const list=await haEntities(n.params.cred);dl.replaceChildren();
      if(k==='entity')list.forEach(e=>{const o=document.createElement('option');o.value=e.entity_id;o.label=[e.name,(e.state+' '+e.unit).trim()].filter(Boolean).join(' · ');dl.appendChild(o)});
      else (list.find(e=>e.entity_id===n.params.entity)?.attrs||[]).forEach(a=>{const o=document.createElement('option');o.value=a;dl.appendChild(o)});
    });
  }else if(k==='map'){
    i.placeholder='sunny=1, cloudy=2, rainy=3';
    const h=document.createElement('div');h.className='ha-help';
    h.textContent='Per gli stati di testo (per esempio il meteo): stato=numero, separati da virgole, decimali con il punto. on/off diventano già 1/0.';
    f.appendChild(h);
  }
}
function refreshHaState(id){
  const el=document.querySelector(`#ngInner .ha-state[data-ha="${id}"]`);if(!el)return;
  const en=(window.getAppLanguage?.()||'it')==='en',L=(it,e)=>en?e:it,st=ngHaStatus[id]||{};
  el.dataset.noTranslate='1';el.classList.toggle('err',!!st.error);el.classList.toggle('on',!st.error&&!!st.state);
  if(st.error)el.textContent='⚠ '+st.error;
  else if(st.state){
    const tm=st.ok_at?new Date(st.ok_at*1000).toLocaleTimeString(en?'en-GB':'it-IT',{hour:'2-digit',minute:'2-digit',second:'2-digit'}):'';
    const num=Number(st.value),conv=st.value!=null&&Number.isFinite(num)&&parseFloat(st.state)!==num;   // stato di testo convertito
    el.textContent=`${L('Letto','Read')}: ${st.state}`+(conv?` → ${Math.round(num*1000)/1000}`:'')+(tm?` · ${tm}`:'');
  }else el.textContent=L('In attesa della prima lettura…','Waiting for the first reading…');
}
function haStatusUpdate(byKey){        // da GET /api/inputs: stato per chiave → stato per nodo
  let changed=false;
  Object.entries(ngHaStatus).forEach(([id,st])=>{
    const rec=st.key&&byKey[st.key];if(!rec)return;
    if(rec.error!==st.error||rec.state!==st.state||rec.ok_at!==st.ok_at||rec.value!==st.value){Object.assign(st,rec);changed=true;refreshHaState(id)}
  });
  return changed;
}
window.addEventListener('pixelanim:languagechange',()=>Object.keys(ngHaStatus).forEach(refreshHaState));
function subgraphOptions(n){
  const cur=Number(n.params.graph_id)||0;
  const list=graphs.filter(g=>g.id!==ng.id).map(g=>[g.id,g.name]);
  const opts=[[0,'— scegli un grafo —'],...list];
  if(cur>0&&!list.some(([id])=>id===cur)) opts.push([cur,missingGraphLabel(cur,n.params.graph_name)]);
  return opts;
}
function animationOptions(n){
  const cur=Number(n.params.anim_id)||0;
  const opts=[[0,'— scegli un\'animazione —'],...animations.map(a=>[Number(a.id),`${a.name} (${a.width}×8)`])];
  if(cur>0&&!opts.some(([id])=>id===cur)) opts.push([cur,(n.params.anim_name||('#'+cur))+' (non trovata)']);
  return opts;
}
function nodeLabel(n){const t=NG_TYPES[n.type];return n.name||(t?t.title:n.type)}
function refreshNodeLabels(){
  if(!ng.graph) return;
  document.querySelectorAll('#ngInner .layer span[data-nid]').forEach(s=>{
    const n=ng.graph.nodes.find(x=>x.id===s.dataset.nid); if(n) s.textContent=`${s.dataset.idx}. ${nodeSummary(n)}`;
  });
  document.querySelectorAll('#ngInner input[data-bind]').forEach(i=>{
    const sourceId=i.dataset.bind.split('.')[0];
    const n=ng.graph.nodes.find(x=>x.id===sourceId); if(n) i.title='Controllato dal nodo '+nodeLabel(n);
    if(i.dataset.port==='text'){
      const v=valueAt(i.dataset.bind);
      if(v!==undefined)i.value=String(v);
    }
  });
}
document.addEventListener('pixelanim:languagechange',()=>refreshNodeLabels());
document.addEventListener('pixelanim:languagechange',()=>renderPlBoardButtons());
function startRename(n,ttl,t){
  if(ttl.querySelector('input')) return;
  const inp=document.createElement('input'); inp.type='text'; inp.maxLength=40; inp.className='rename-input';
  inp.value=n.name||''; inp.placeholder=t.title;
  ttl.textContent=''; ttl.appendChild(inp); inp.focus(); inp.select();
  let done=false;
  const finish=save=>{
    if(done) return; done=true;
    if(save){
      const v=inp.value.trim().slice(0,40);
      const old=n.name||'';
      if(v && v!==t.title) n.name=v; else delete n.name;
      if((n.name||'')!==old){ ngDirtyOnly(); }
    }
    ttl.textContent=n.name||t.title;
    if(n.name) ttl.dataset.noTranslate='1'; else delete ttl.dataset.noTranslate;
    ttl.title=n.name?`${t.title} · doppio clic per rinominare`:'Doppio clic per rinominare';
    refreshNodeLabels();
  };
  inp.onkeydown=e=>{ e.stopPropagation(); if(e.key==='Enter'){e.preventDefault();finish(true)} else if(e.key==='Escape'){e.preventDefault();finish(false)} };
  inp.onblur=()=>finish(true);
  inp.onpointerdown=e=>e.stopPropagation();
}
function nextNodeId(){return 'n'+(1+Math.max(0,...ng.graph.nodes.map(n=>parseInt(String(n.id).slice(1),10)||0)))}

function nodeSummary(n){ const s=nodeSummaryBase(n)+(n.type!=='value'&&kfPorts(n).length?' ◆':''); return n.name?`${n.name} — ${s}`:s; }
function nodeSummaryBase(n){
  // Il riepilogo contiene testi dell'utente (nomi, testo, chiavi): è escluso dalla traduzione automatica
  // e viene generato già nella lingua corrente (rigenerato al cambio lingua da refreshNodeLabels).
  const en = (window.getAppLanguage?.() || 'it') === 'en';
  const L = (it, eng) => en ? eng : it;
  const p = n.params || {};
  const rf = Number(p.range_from) || 0;
  const rt = Number(p.range_to) || 0;
  const rng = (rf || rt) ? ` [${rf}-${rt || '∞'}s]` : '';
  const mono = p.modo === 'mono';
  if (n.type === 'text')      return `${L('Testo','Text')}: ${(p.text || '').slice(0,14)}` + rng;
  if (n.type === 'pixel')     return `Pixel (${p.x ?? 0},${p.y ?? 0})` + rng;
  if (n.type === 'line')      return `${L('Linea','Line')} (${p.x ?? 0},${p.y ?? 0})→(${p.x2 ?? 7},${p.y2 ?? 7})${Number(p.th) > 1 ? L(' sp.',' th.') + p.th : ''}` + rng;
  if (n.type === 'rect')      return `${L('Rettangolo','Rectangle')} ${p.w ?? 0}×${p.h ?? 0}` + rng;
  if (n.type === 'arc')       return `${p.fill ? L('Settore','Sector') : L('Arco','Arc')} ${p.ang ?? 270}° r=${p.r ?? 3}${Number(p.rot) ? ` ${L('da','from')} ${p.rot}°` : ''}${!p.fill && Number(p.th) > 1 ? ` ${L('spess.','thick')} ${p.th}` : ''}` + rng;
  if (n.type === 'gauge')     return `Gauge ${p.vmin ?? 0}…${p.vmax ?? 100} (${(en ? {line:'line',arrow:'arrow',dot:'dot',tick:'tick',bar:'filled arc'} : {line:'linea',arrow:'freccia',dot:'punto',tick:'tacca',bar:'arco riempito'})[p.ind || 'line']})` + rng;
  if (n.type === 'polygon')   return (p.forma === 'star' ? `${L('Stella','Star')} ${p.lati ?? 5} ${L('punte','points')} r=${p.r ?? 3}/${p.ri ?? 50}%` : `${L('Poligono','Polygon')} ${p.lati ?? 5} ${L('lati','sides')} r=${p.r ?? 3}`) + `${Number(p.rot) ? ` ${p.rot}°` : ''}${p.fill ? L(' pieno',' filled') : ''}` + rng;
  if (n.type === 'circle')    return ((Number(p.ry) > 0 && Number(p.ry) !== Number(p.r ?? 4)) ? `${L('Ellisse','Ellipse')} ${p.r ?? 4}×${p.ry}` : `${L('Cerchio','Circle')} r=${p.r ?? 4}`) + rng;
  if (n.type === 'gradient')  return `${L('Gradiente','Gradient')} ${p.w ?? 0}×${p.h ?? 0}` + rng;
  if (n.type === 'bitmap')    return `Bitmap ${p.w || 8}×${p.h || 8} · ${(p.frames||[]).length || 1} frame` + rng;
  if (n.type === 'value')     return `${L('Valore','Value')} ${kfOf(n).length ? `◆${kfOf(n).length}` : (p.v ?? 0)}` + rng;
  if (n.type === 'time')      return `${L('Tempo','Time')} ${p.mode === 'once' ? L('una volta','once') + (Number(p.delay) > 0 ? ` +${p.delay}s` : '') + (Number(p.hold) > 0 ? ` ⏸${p.hold}s` : '') : (p.mode || 'linear')} ${p.period || 4}s [${p.min ?? 0}..${p.max ?? 31}]` + rng;
  if (n.type === 'random')    return `${L('Casuale','Random')} [${p.min ?? 0}..${p.max ?? 31}] ${L('ogni','every')} ${p.step ?? 1} fr` + rng;
  if (n.type === 'animation') return `${L('Animazione','Animation')}: ${p.anim_name || '—'} (${mono ? L('monocromatico','monochrome') : 'palette'}${Number(p.hold) > 1 ? ', ×' + p.hold : ''})` + rng;
  if (n.type === 'subgraph')  return `${L('Grafo','Graph')}: ${p.graph_name || '—'} (${p.size || '8x8'}, ${mono ? L('monocromatico','monochrome') : L('colori','colors')})` + rng;
  if (n.type === 'viewport')  return `Viewport X:${p.x ?? 0} Y:${p.y ?? 0}${p.free ? L(' · libero',' · free') : ''}` + ((Number(p.cw) || Number(p.ch)) ? ` · ${L('tela','canvas')} ${Number(p.cw) || 'auto'}×${Number(p.ch) || 'auto'}` : '') + rng;
  if (n.type === 'algo')      return `${L('Algoritmico','Algorithmic')} ${p.w ?? 8}×${p.h ?? 8}, ${p.frames ?? 32} fr` + rng;
  if (n.type === 'if')        return `${L('Se','If')} ${p.cond || '—'}` + rng;
  if (n.type === 'for')       return `${L('Per','For')} i = ${p.inizio ?? 0} → ${p.fine ?? 7}${Number(p.passo ?? 1) !== 1 ? ` ${L('passo','step')} ${p.passo}` : ''}` + rng;
  if (n.type === 'fmt')       return `${L('Formato','Format')} «${p.fmt ?? ''}»` + rng;
  if (n.type === 'math')      return `${L('Matematica','Math')} (A ${({add:'+',sub:'−',mul:'×',div:'÷'})[p.op] || '+'} B)` + rng;
  if (n.type === 'width')     return `${L('Larghezza','Width')} (${p.misura === 'box' ? L('ingombro','bounding box') : L('pixel accesi','lit pixels')})` + rng;
  if (n.type === 'external')  return `Input: ${p.key || '—'} (default ${p.default ?? 0})` + rng;
  if (n.type === 'ha')        return `HA: ${p.entity || '—'}${p.attr ? ' · ' + p.attr : ''}` + rng;
  if (n.type === 'repeat')    return `${L('Ripetizioni','Repeat')} ${p.nx || 3}×${p.ny || 3}` + rng;
  if (n.type === 'combine')   return `${L('Combina','Combine')} (${(en ? {unione:'union',sottrai:'subtract',intersezione:'intersection',xor:'xor'} : {unione:'unione',sottrai:'sottrai',intersezione:'intersezione',xor:'xor'})[p.modo || 'sottrai'] || p.modo})` + rng;
  if (n.type === 'tr_from')   return L('Da: frame uscente','From: outgoing frame') + rng;
  if (n.type === 'tr_to')     return L('A: frame entrante','To: incoming frame') + rng;
  if (n.type === 'progress')  return `${L('Progresso','Progress')} ${p.da ?? 0}→${p.a ?? 1} × ${(en ? {w:'width',h:'height',pct:'%',px:'px'} : {w:'larghezza',h:'altezza',pct:'%',px:'px'})[p.unit] || L('larghezza','width')}` + rng;
  if (n.type === 'mix')       return `Mix (${(en ? {fade:'fade',dissolve:'pixel dissolve',mask:'mask'} : {fade:'dissolvenza',dissolve:'a pixel',mask:'maschera'})[p.modo] || L('dissolvenza','fade')})` + rng;
  if (n.type === 'color')     return `${L('Colora','Colorize')} (${p.col ?? 2})` + rng;
  if (n.type === 'move')      return `${L('Muovi','Move')} (vx:${p.vx || 0}, vy:${p.vy || 0})` + rng;
  if (n.type === 'rotate')    return `${L('Ruota','Rotate')} (${p.a0 || 0}° + ${p.vel || 15}°)` + rng;
  if (n.type === 'scale')     return `${L('Scala','Scale')} (${p.s0 || 0.5})` + rng;
  if (n.type === 'mirror')    return `${L('Specchia','Mirror')} (${p.h ? 'H' : ' '}${p.v ? 'V' : ' '})` + rng;
  if (n.type === 'blink')     return `${L('Lampeggia','Blink')} (${p.on ?? 1}/${p.off ?? 1})` + rng;
  if (n.type === 'trail')     return `${L('Scia','Trail')} (n=${p.n ?? 3}, ${L('passo','step')}=${p.passo ?? 1})` + rng;
  return `${L('Ora','Clock')} ${p.part || 'HH:MM'}` + rng;
}

function bringToFront(el){ if(!el)return; el.style.zIndex = ++ngZTop; }
function layoutPorts(){
  document.querySelectorAll('#ngInner .node[data-id]').forEach(nodeEl=>{
    const collapsed=nodeEl.classList.contains('collapsed');
    const ins=[...nodeEl.querySelectorAll('.port.i.dyn.inport')];
    ins.forEach((p,idx)=>{
      const row=!collapsed&&nodeEl.querySelector(`[data-inrow="${p.dataset.port}"]`);   // nodo Se: allineate alle loro righe
      p.style.top=(row&&row.offsetParent ? row.offsetTop+row.offsetHeight/2-7 : collapsed ? (ins.length===1 ? 8 : 2+idx*14) : 16+idx*22)+'px';
    });
    const vo=nodeEl.querySelector('.if-value-out'),orow=nodeEl.querySelector('[data-outrow]');
    if(vo)vo.style.top=(!collapsed&&orow&&orow.offsetParent ? orow.offsetTop+orow.offsetHeight/2-7 : 18)+'px';
    nodeEl.querySelectorAll('.port.i.dyn:not(.inport)').forEach(portEl=>{
      if(collapsed){      // nodo chiuso: restano visibili solo le porte già collegate, tutte nell'intestazione
        portEl.style.display=portEl.classList.contains('bound')?'':'none';
        portEl.style.top='8px'; portEl.style.pointerEvents='none';
        return;
      }
      portEl.style.display=''; portEl.style.pointerEvents='';
      const port=portEl.dataset.port;
      const inp=nodeEl.querySelector(`input[data-port="${port}"]`);
      if(inp && inp.offsetParent){ portEl.style.top = (inp.offsetTop + inp.offsetHeight/2 - 7) + 'px'; }
    });
  });
}

function renderNodes(){
  const inner=$('ngInner');
  [...inner.querySelectorAll('.node')].forEach(e=>e.remove());
  ng.graph.nodes.forEach(n=>inner.appendChild(buildNode(n)));
  inner.appendChild(buildOut());
  layoutPorts(); drawWires(); applySelection();
  // Mantieni la palette coerente con il tipo di grafo anche dopo aggiunta/rimozione nodi.
  if(typeof applyKindUI==='function') applyKindUI();
  tlRender();
  if(!$('nodesView').classList.contains('hidden')) startTick();
}
function mkField(label,el,wide){
  const d=document.createElement('div');if(wide)d.className='wide';
  const l=document.createElement('label');l.textContent=label;d.append(l,el);return d;
}
const HEX6=/^#[0-9a-f]{6}$/i;
function colorCss(v,fallback){
  if(typeof v==='string'&&HEX6.test(v))return v;
  return palette[v]||fallback||'#39c98a';
}
function graphPaletteLocked(){
  return !!(ng.graph&&ng.graph.palette_mode==='manual'&&Array.isArray(ng.graph.palette)&&ng.graph.palette.length===16);
}
/* Colore di un parametro: intero 0..15 = voce della palette globale, "#rrggbb" = colore libero.
   Con la palette del grafo bloccata le caselle sono quelle del grafo (scrivono l'esadecimale). */
function colorPicker(n,field){
  const key=field||'color';
  const locked=graphPaletteLocked();
  const src=locked?ng.graph.palette:palette;
  const wrap=document.createElement('div');
  const box=document.createElement('div');box.className='sw';
  const isSel=(i,cur)=>{
    if(i===0)return cur===0;
    if(locked)return typeof cur==='string'&&cur.toLowerCase()===String(src[i]).toLowerCase();
    return cur===i;
  };
  const free=document.createElement('div');free.className='swfree';
  const inp=document.createElement('input');inp.type='color';
  const refresh=()=>{
    const cur=n.params[key]??1;
    box.querySelectorAll('button').forEach((x,j)=>x.classList.toggle('sel',isSel(j,cur)));
    inp.value=HEX6.test(cur)?String(cur).toLowerCase():(HEX6.test(palette[cur])?palette[cur]:'#ffffff');
  };
  const apply=v=>{
    n.params[key]=v;refresh();ngChanged();
    if(n.type==='bitmap'&&key==='color'){
      const editor=document.querySelector(`#ngInner .node[data-id="${n.id}"] .bitmap-editor`);
      if(editor){editor.querySelectorAll('.bm-cell').forEach(cell=>cell.style.setProperty('--c',colorCss(v)))}
    }
  };
  for(let i=0;i<16;i++){
    const b=document.createElement('button');b.type='button';b.title=i===0?'0 · spento':(locked?String(src[i]):String(i));
    b.style.background=src[i]||'#000';if(i===0)b.textContent='✕';
    b.onclick=()=>apply(i===0?0:(locked?String(src[i]).toLowerCase():i));
    box.appendChild(b);
  }
  inp.oninput=()=>apply(inp.value.toLowerCase());
  free.append(inp,document.createTextNode(' colore libero'));
  refresh();
  wrap.append(box,free);
  return wrap;
}
const bmUnlockedNodes=new WeakSet();   // bitmap sbloccate (default: tutte bloccate); lo stato non viene salvato nel grafo
// Cronologia annulla/ripristina e frame attivo per nodo: sopravvivono al ridisegno dei nodi (collegamenti, nodi aggiunti…)
const bmHistory=new WeakMap();
function createBitmapEditor(n){
  const p=n.params;
  const clamp=(v,a,b)=>Math.max(a,Math.min(b,Number(v)||a));
  p.w=clamp(p.w||8,1,128); p.h=clamp(p.h||8,1,128);
  const blank=()=> '0'.repeat(p.w*p.h);
  // Palette della bitmap: se non ne ha una propria usa quella globale. Modificare un colore crea la palette propria (solo di questa bitmap).
  const pal=()=>(Array.isArray(p.palette)&&p.palette.length===16)?p.palette:palette;
  if(!Array.isArray(p.frames)||!p.frames.length){
    if(typeof p.bits==='string' && p.bits.length>=16){
      const old=(p.bits+'0'.repeat(16)).slice(0,16); let f='';
      for(let y=0;y<8;y++){const b=parseInt(old.slice(y*2,y*2+2),16)||0;for(let x=0;x<8;x++)f+=(b&(1<<(7-x)))?(p.color||1).toString(16):'0';}
      p.w=8;p.h=8;p.frames=[f];delete p.bits;
    } else p.frames=[blank()];
  }
  p.frames=p.frames.map(f=>String(f||'').toUpperCase().replace(/[^0-9A-F]/g,'').padEnd(p.w*p.h,'0').slice(0,p.w*p.h));
  if(!p.frames.length)p.frames=[blank()];
  p.frame_durations=Array.isArray(p.frame_durations)?p.frame_durations.slice(0,p.frames.length):[]; while(p.frame_durations.length<p.frames.length)p.frame_durations.push(100);
  if(!bmHistory.has(n))bmHistory.set(n,{undo:[],redo:[],active:0});
  const hist=bmHistory.get(n);
  let active=Math.max(0,Math.min(hist.active||0,p.frames.length-1)), tool='pen', onion=true, drawing=false, start=null, preview=null, strokeValue=1;
  let zoom=1, ox=0, oy=0, spaceDown=false, panning=null, locked=!bmUnlockedNodes.has(n), rowsSync=[], editSnap=null, remapBusy=false;
  const undoStack=hist.undo; const redoStack=hist.redo; const maxUndo=50; let strokeSnapshot=null; let focusMode=false;
  const root=document.createElement('div');root.className='bm-editor';
  const top=document.createElement('div');top.className='bm-toolbar';
  const dims=document.createElement('div');dims.className='bm-dimensions';
  const wIn=document.createElement('input');wIn.type='number';wIn.min=1;wIn.max=128;wIn.value=p.w;wIn.title='Larghezza';
  const hIn=document.createElement('input');hIn.type='number';hIn.min=1;hIn.max=128;hIn.value=p.h;hIn.title='Altezza';
  const resizeBtn=document.createElement('button');resizeBtn.type='button';resizeBtn.textContent='Applica';resizeBtn.title='Ridimensiona mantenendo i pixel in alto a sinistra';
  dims.append('W',wIn,'H',hIn,resizeBtn);
  const lockBtn=document.createElement('button');lockBtn.type='button';lockBtn.className='bm-lock';
  const remapBtn=document.createElement('button');remapBtn.type='button';remapBtn.textContent='🎨 Colori';remapBtn.title='Cambia i colori usati nell’animazione (anche dopo un’importazione GIF)';
  const remapBox=document.createElement('div');remapBox.className='bm-remap hidden';
  const toolBox=document.createElement('div');toolBox.className='bm-tools';
  const tools=[['pen','✎','Pennello'],['erase','⌫','Gomma'],['line','╱','Linea'],['circle','◯','Cerchio'],['rect','▭','Rettangolo'],['triangle','△','Triangolo'],['pick','💧','Contagocce: preleva il colore di un pixel'],['pan','✋','Sposta la vista (anche tasto centrale/destro del mouse, oppure Spazio + trascina)']];
  function selectTool(id){tool=id;toolBox.querySelectorAll('button').forEach(x=>x.classList.toggle('active',x.dataset.tool===tool));updateCursor();}
  function updateCursor(){canvas.style.cursor=panning?'grabbing':(tool==='pan'||spaceDown)?'grab':(locked?'default':'crosshair')}
  tools.forEach(([id,glyph,label])=>{const b=document.createElement('button');b.type='button';b.textContent=glyph;b.title=label;b.dataset.tool=id;b.classList.toggle('active',id===tool);b.onclick=()=>selectTool(id);toolBox.appendChild(b)});
  const undoBtn=document.createElement('button');undoBtn.type='button';undoBtn.textContent='↶';undoBtn.title='Annulla (Ctrl+Z)';undoBtn.disabled=true;
  const redoBtn=document.createElement('button');redoBtn.type='button';redoBtn.textContent='↷';redoBtn.title='Ripristina (Ctrl+Y)';redoBtn.disabled=true;
  const focusBtn=document.createElement('button');focusBtn.type='button';focusBtn.textContent='⛶';focusBtn.title='Apri editor animazione a schermo intero';
  const onionLabel=document.createElement('label');onionLabel.className='bm-onion';const onionChk=document.createElement('input');onionChk.type='checkbox';onionChk.checked=true;onionChk.onchange=()=>{onion=onionChk.checked;draw()};onionLabel.append(onionChk,' Onion skin');
  const framesBar=document.createElement('div');framesBar.className='bm-frames';
  const gifInput=document.createElement('input');gifInput.type='file';gifInput.accept='image/gif,image/png,.gif,.png';gifInput.hidden=true;
  const importGif=document.createElement('button');importGif.type='button';importGif.textContent='⇧ GIF/PNG';importGif.title='Importa un’immagine GIF o PNG (tutti i frame se è animata)';importGif.onclick=()=>gifInput.click();
  const exportGif=document.createElement('button');exportGif.type='button';exportGif.textContent='⇩ GIF';exportGif.title='Esporta l’animazione come GIF';
  exportGif.onclick=async()=>{
    const def=Math.max(1,Math.min(32,Math.round(256/Math.max(p.w,p.h))));
    const v=prompt(`Ingrandimento: pixel GIF per ogni punto (1–32).\nSuggerito ${def} → ${p.w*def}×${p.h*def} px`,String(def));if(v===null)return;
    const scale=clamp(v,1,32);const old=exportGif.textContent;exportGif.disabled=true;exportGif.textContent='Esporto…';
    try{
      const res=await fetch('/api/bitmap/export-gif',{method:'POST',headers:JSONH,body:JSON.stringify({w:p.w,h:p.h,frames:p.frames,durations:p.frame_durations,palette:pal(),scale})});
      if(!res.ok){const d=await res.json().catch(()=>({}));throw new Error(d.detail||'Esportazione GIF non riuscita')}
      const url=URL.createObjectURL(await res.blob());const a=document.createElement('a');a.href=url;a.download='bitmap.gif';document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),2000);
      hint.textContent=`GIF esportata · ${p.frames.length} frame · ${p.w*scale}×${p.h*scale} px`;
    }catch(err){alert(err.message||String(err))}finally{exportGif.disabled=false;exportGif.textContent=old}
  };
  const zoomBox=document.createElement('div');zoomBox.className='bm-zoom';
  const zoomOutBtn=document.createElement('button');zoomOutBtn.type='button';zoomOutBtn.textContent='−';zoomOutBtn.title='Riduci zoom (−)';
  const zoomLbl=document.createElement('button');zoomLbl.type='button';zoomLbl.textContent='100%';zoomLbl.title='Vista intera (0)';
  const zoomInBtn=document.createElement('button');zoomInBtn.type='button';zoomInBtn.textContent='+';zoomInBtn.title='Ingrandisci (+) · rotella del mouse per zoomare sul punto';
  zoomBox.append('Zoom',zoomOutBtn,zoomLbl,zoomInBtn);
  top.append(lockBtn,dims,toolBox,zoomBox,undoBtn,redoBtn,onionLabel,focusBtn,importGif,exportGif,remapBtn);
  const rangeBox=document.createElement('div');rangeBox.className='bm-range';
  const inLabel=document.createElement('label');inLabel.textContent='IN ';const inInput=document.createElement('input');inInput.type='number';inInput.min=1;inInput.value=1;inInput.title='Primo frame da conservare';inLabel.append(inInput);
  const outLabel=document.createElement('label');outLabel.textContent='OUT ';const outInput=document.createElement('input');outInput.type='number';outInput.min=1;outInput.value=p.frames.length;outInput.title='Ultimo frame da conservare';outLabel.append(outInput);
  const trimBtn=document.createElement('button');trimBtn.type='button';trimBtn.textContent='✂ Taglia';trimBtn.title='Conserva solo l’intervallo IN–OUT';const durationBtn=document.createElement('button');durationBtn.type='button';durationBtn.textContent='Durata frame';durationBtn.onclick=()=>{const v=prompt('Durata frame in millisecondi (20–10000)',String(p.frame_durations[active]||100));if(v===null)return;const ms=clamp(v,20,10000);pushUndo();p.frame_durations[active]=ms;ngChanged()};rangeBox.append(inLabel,outLabel,trimBtn,durationBtn);
  const canvas=document.createElement('canvas');canvas.className='bm-canvas';canvas.tabIndex=0;canvas.setAttribute('aria-label','Editor bitmap');canvas.title='Disegna · Ctrl+Z per annullare';canvas.style.aspectRatio=`${p.w}/${p.h}`;
  const hint=document.createElement('div');hint.className='bm-hint';hint.textContent='Tasto sinistro: disegna (colore 0 cancella). Rotella: zoom sul punto · ✋, tasto centrale o Spazio+trascina: sposta · ← → cambia frame (anche senza cliccare, con il mouse sopra l’editor).';
  const colors=document.createElement('div');colors.className='bm-colors';
  let selectedColor=clamp(p.color??1,0,15);
  for(let i=0;i<16;i++){const b=document.createElement('button');b.type='button';b.title=i===0?'0 · gomma':`Colore ${i}`;b.style.background=pal()[i]||'#000';if(i===0)b.textContent='×';b.classList.toggle('active',i===selectedColor);b.onclick=()=>{selectedColor=i;colors.querySelectorAll('button').forEach((x,j)=>x.classList.toggle('active',j===i));};colors.appendChild(b)}
  function refreshColorBar(){colors.querySelectorAll('button').forEach((b,i)=>{b.style.background=pal()[i]||'#000'})}
  const pickInput=document.createElement('input');pickInput.type='color';pickInput.className='bm-pick';pickInput.tabIndex=-1;
  colors.querySelectorAll('button').forEach((b,i)=>{if(i>0){b.title+=' · doppio clic: modifica il colore';b.ondblclick=()=>{pickInput.dataset.slot=String(i);pickInput.value=pal()[i];pickInput.click()}}});
  pickInput.oninput=()=>colorEdit(Number(pickInput.dataset.slot),pickInput.value);
  pickInput.onchange=()=>commitColorEdit();
  colors.appendChild(pickInput);
  const stage=document.createElement('div');stage.className='bm-stage';stage.append(canvas);
  const focusBar=document.createElement('div');focusBar.className='bm-focusbar';
  const focusTitle=document.createElement('strong');focusTitle.textContent='Editor Bitmap · schermo intero';
  const compactBtn=document.createElement('button');compactBtn.type='button';compactBtn.className='bm-compact-btn';compactBtn.textContent='⤡ Torna alla finestra compatta';compactBtn.title='Chiude lo schermo intero e riporta l’editor nel nodo (Esc)';compactBtn.onclick=()=>setFocusMode(false);
  focusBar.append(focusTitle,compactBtn);
  root.append(focusBar,top,gifInput,rangeBox,remapBox,framesBar,stage,colors,hint);
  const ctx=canvas.getContext('2d');
  const idx=(x,y)=>y*p.w+x;
  const current=()=>p.frames[active];
  const get=(f,x,y)=>x<0||y<0||x>=p.w||y>=p.h?0:parseInt(f[idx(x,y)]||'0',16)||0;
  const set=(f,x,y,v)=>{if(x>=0&&y>=0&&x<p.w&&y<p.h) f=f.slice(0,idx(x,y))+v.toString(16).toUpperCase()+f.slice(idx(x,y)+1);return f};
  function snapshot(){return {w:p.w,h:p.h,frames:p.frames.slice(),frame_durations:p.frame_durations.slice(),active,palette:Array.isArray(p.palette)?p.palette.slice():null};}
  function pushUndo(snap=snapshot()){undoStack.push(snap);if(undoStack.length>maxUndo)undoStack.shift();redoStack.length=0;refreshUndo();}
  function restoreSnapshot(s){p.w=s.w;p.h=s.h;layoutCanvas();p.frames=s.frames.slice();p.frame_durations=(s.frame_durations||p.frames.map(()=>100)).slice();if(s.palette)p.palette=s.palette.slice();else delete p.palette;refreshColorBar();active=Math.max(0,Math.min(s.active,p.frames.length-1));wIn.value=p.w;hIn.value=p.h;canvas.style.aspectRatio=`${p.w}/${p.h}`;renderFrames();draw();ngChanged();}
  function refreshUndo(){undoBtn.disabled=!undoStack.length;redoBtn.disabled=!redoStack.length;undoBtn.title=undoStack.length?`Annulla (Ctrl+Z) · ${undoStack.length} disponibili`:'Nessuna modifica da annullare';redoBtn.title=redoStack.length?`Ripristina (Ctrl+Y) · ${redoStack.length} disponibili`:'Nessuna modifica da ripristinare';}
  function settlePending(){if(editSnap){pushUndo(editSnap);editSnap=null}}   // modifica colore in corso: diventa un passo annullabile
  function undo(){if(locked||drawing)return;settlePending();if(!undoStack.length)return;redoStack.push(snapshot());restoreSnapshot(undoStack.pop());refreshUndo();}
  function redo(){if(locked||drawing||!redoStack.length)return;undoStack.push(snapshot());restoreSnapshot(redoStack.pop());refreshUndo();}
  undoBtn.onclick=undo;redoBtn.onclick=redo;
  let focusPlaceholder=null;
  function setFocusMode(on){if(on===focusMode)return;focusMode=on;if(on){focusPlaceholder=document.createComment('bitmap-editor-position');root.parentNode?.insertBefore(focusPlaceholder,root);document.body.appendChild(root);}else{root.classList.remove('bm-focus-mode');if(focusPlaceholder?.parentNode)focusPlaceholder.parentNode.insertBefore(root,focusPlaceholder);focusPlaceholder?.remove();focusPlaceholder=null;}root.classList.toggle('bm-focus-mode',focusMode);if(focusMode)root.focus({preventScroll:true});layoutCanvas();requestAnimationFrame(()=>{layoutCanvas();draw()});focusBtn.textContent=focusMode?'⤢':'⛶';focusBtn.title=focusMode?'Esci dall’editor a schermo intero':'Apri editor animazione a schermo intero';}
  const docKey=e=>{
    if(!root.isConnected){document.removeEventListener('keydown',docKey);return}
    if(e.defaultPrevented||e.altKey||document.querySelector('.bm-import-modal'))return;
    const t=e.target;
    if(t instanceof HTMLInputElement||t instanceof HTMLTextAreaElement||t instanceof HTMLSelectElement||(t instanceof Element&&root.contains(t)))return; // dentro l’editor gestisce già il suo listener
    if(e.ctrlKey||e.metaKey){   // Ctrl+Z / Ctrl+Y anche senza fuoco, con il mouse sopra l’editor (o a schermo intero)
      const k=e.key.toLowerCase();if(k!=='z'&&k!=='y')return;
      if(!focusMode&&!root.matches(':hover'))return;
      e.preventDefault();e.stopPropagation();if(k==='y'||e.shiftKey)redo();else undo();return;
    }
    if(e.key==='Escape'&&focusMode){e.preventDefault();setFocusMode(false);return}
    if(e.key!=='ArrowLeft'&&e.key!=='ArrowRight')return;
    if(!focusMode&&!root.matches(':hover'))return; // nel nodo compatto: solo con il mouse sopra l’editor
    e.preventDefault();goFrame(e.key==='ArrowLeft'?-1:1);
  };
  document.addEventListener('keydown',docKey);
  focusBtn.onclick=()=>setFocusMode(!focusMode);
  root.tabIndex=0;root.addEventListener('keydown',e=>{if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='z'){if(e.target instanceof HTMLInputElement||e.target instanceof HTMLTextAreaElement)return;e.preventDefault();e.stopPropagation();if(e.shiftKey)redo();else undo();}else if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='y'){e.preventDefault();e.stopPropagation();redo();}else if(e.key==='Escape'&&focusMode){e.preventDefault();setFocusMode(false);}else if(!e.ctrlKey&&!e.metaKey&&!e.altKey&&!(e.target instanceof HTMLInputElement||e.target instanceof HTMLTextAreaElement||e.target instanceof HTMLSelectElement)){
    if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();e.stopPropagation();goFrame(e.key==='ArrowLeft'?-1:1);}
    else if(e.key==='+'||e.key==='='){e.preventDefault();e.stopPropagation();setZoom(zoom*1.5);}
    else if(e.key==='-'||e.key==='_'){e.preventDefault();e.stopPropagation();setZoom(zoom/1.5);}
    else if(e.key==='0'){e.preventDefault();e.stopPropagation();resetView();}
    else if(e.key===' '&&(e.target===canvas||e.target===root)){e.preventDefault();e.stopPropagation();if(!spaceDown){spaceDown=true;updateCursor()}}
  }});
  root.addEventListener('keyup',e=>{if(e.key===' '&&spaceDown){spaceDown=false;updateCursor()}});root.addEventListener('focusout',()=>{if(spaceDown){spaceDown=false;updateCursor()}});
  function linePoints(x0,y0,x1,y1){const out=[];let dx=Math.abs(x1-x0),sx=x0<x1?1:-1,dy=-Math.abs(y1-y0),sy=y0<y1?1:-1,err=dx+dy;while(true){out.push([x0,y0]);if(x0===x1&&y0===y1)break;const e=2*err;if(e>=dy){err+=dy;x0+=sx}if(e<=dx){err+=dx;y0+=sy}}return out}
  function shapePixels(a,b,kind){const x0=Math.min(a.x,b.x),x1=Math.max(a.x,b.x),y0=Math.min(a.y,b.y),y1=Math.max(a.y,b.y);if(kind==='line')return linePoints(a.x,a.y,b.x,b.y);if(kind==='rect'){const out=[];for(let x=x0;x<=x1;x++){out.push([x,y0],[x,y1])}for(let y=y0;y<=y1;y++){out.push([x0,y],[x1,y])}return out}if(kind==='circle'){const rx=Math.max(0.5,(x1-x0)/2),ry=Math.max(0.5,(y1-y0)/2),cx=(x0+x1)/2,cy=(y0+y1)/2,out=[];for(let y=y0;y<=y1;y++)for(let x=x0;x<=x1;x++){const d=Math.abs(((x-cx)/rx)**2+((y-cy)/ry)**2-1);if(d<Math.max(0.45,1/Math.max(rx,ry)))out.push([x,y])}return out}if(kind==='triangle'){const ax=(x0+x1)/2,ay=y0,bx=x0,by=y1,cx=x1,cy=y1;return [...linePoints(ax,ay,bx,by),...linePoints(bx,by,cx,cy),...linePoints(cx,cy,ax,ay)]}return []}
  const zMax=()=>Math.max(1,Math.min(32,Math.min(p.w,p.h)/2));
  function clampView(){zoom=Math.max(1,Math.min(zMax(),zoom));ox=Math.max(0,Math.min(p.w-p.w/zoom,ox));oy=Math.max(0,Math.min(p.h-p.h/zoom,oy));}
  function updateZoomUi(){zoomLbl.textContent=Math.round(zoom*100)+'%';zoomOutBtn.disabled=zoom<=1.001;zoomInBtn.disabled=zoom>=zMax()-0.001;}
  function setZoom(nz,ax,ay){const W=canvas.clientWidth,H=canvas.clientHeight;if(W<2||H<2)return;if(ax==null){ax=W/2;ay=H/2}
    const gx=ox+ax/(W/p.w*zoom),gy=oy+ay/(H/p.h*zoom);zoom=Math.max(1,Math.min(zMax(),nz));
    ox=gx-ax/(W/p.w*zoom);oy=gy-ay/(H/p.h*zoom);clampView();updateZoomUi();draw();}
  function resetView(){zoom=1;ox=0;oy=0;updateZoomUi();draw();}
  zoomInBtn.onclick=()=>setZoom(zoom*1.5);zoomOutBtn.onclick=()=>setZoom(zoom/1.5);zoomLbl.onclick=resetView;
  function layoutCanvas(){
    // Dimensiona l'area mantenendo celle quadrate: a schermo intero riempie lo spazio disponibile, nel nodo max 320 px.
    const aw=Math.min(stage.clientWidth,focusMode?Infinity:320),ah=focusMode?stage.clientHeight:320;if(!(aw>=20)||ah<20)return;
    const k=Math.min((aw-2)/p.w,(ah-2)/p.h);canvas.style.maxWidth='none';canvas.style.maxHeight='none';
    canvas.style.width=Math.max(20,Math.floor(p.w*k)+2)+'px';canvas.style.height=Math.max(20,Math.floor(p.h*k)+2)+'px';
  }
  function draw(){
    const W=canvas.clientWidth,H=canvas.clientHeight;if(W<2||H<2)return;
    canvas.style.aspectRatio=`${p.w}/${p.h}`;
    const dpr=window.devicePixelRatio||1,bw=Math.round(W*dpr),bh=Math.round(H*dpr);if(canvas.width!==bw)canvas.width=bw;if(canvas.height!==bh)canvas.height=bh;
    ctx.setTransform(dpr,0,0,dpr,0,0);clampView();updateZoomUi();
    const cw=W/p.w*zoom,ch=H/p.h*zoom;
    ctx.globalAlpha=1;ctx.clearRect(0,0,W,H);ctx.fillStyle='#101720';ctx.fillRect(0,0,W,H);
    const x0=Math.max(0,Math.floor(ox)),x1=Math.min(p.w-1,Math.ceil(ox+p.w/zoom)-1),y0=Math.max(0,Math.floor(oy)),y1=Math.min(p.h-1,Math.ceil(oy+p.h/zoom)-1);
    const cell=(x,y)=>{const px=Math.round((x-ox)*cw),py=Math.round((y-oy)*ch);ctx.fillRect(px,py,Math.round((x+1-ox)*cw)-px,Math.round((y+1-oy)*ch)-py)};
    if(onion&&p.frames.length>1){ctx.globalAlpha=.22;for(const fi of [active-1,active+1])if(fi>=0&&fi<p.frames.length){const f=p.frames[fi];for(let y=y0;y<=y1;y++)for(let x=x0;x<=x1;x++){const v=get(f,x,y);if(v){ctx.fillStyle=pal()[v]||'#fff';cell(x,y)}}}}
    ctx.globalAlpha=1;const f=current();for(let y=y0;y<=y1;y++)for(let x=x0;x<=x1;x++){const v=get(f,x,y);if(v){ctx.fillStyle=pal()[v]||'#39c98a';cell(x,y)}}
    if(preview&&start){ctx.globalAlpha=.85;ctx.fillStyle=selectedColor?pal()[selectedColor]:'#fff';for(const [x,y] of shapePixels(start,preview,tool))if(x>=x0&&x<=x1&&y>=y0&&y<=y1)cell(x,y);ctx.globalAlpha=1}
    if(Math.min(cw,ch)>=4){ctx.strokeStyle='rgba(255,255,255,.17)';ctx.lineWidth=1;ctx.beginPath();for(let x=x0;x<=x1+1;x++){const px=Math.round((x-ox)*cw)+.5;ctx.moveTo(px,0);ctx.lineTo(px,H)}for(let y=y0;y<=y1+1;y++){const py=Math.round((y-oy)*ch)+.5;ctx.moveTo(0,py);ctx.lineTo(W,py)}ctx.stroke()}
  }
  // Con lo zoom del grafo (transform: scale) getBoundingClientRect è in pixel di schermo mentre clientWidth è in pixel di layout:
  // si divide per il fattore di scala per ottenere coordinate locali al canvas.
  function localXY(cx,cy){const r=canvas.getBoundingClientRect();const sx=(r.width/(canvas.offsetWidth||1))||1,sy=(r.height/(canvas.offsetHeight||1))||1;return{x:(cx-r.left)/sx-canvas.clientLeft,y:(cy-r.top)/sy-canvas.clientTop,sx,sy}}
  function point(e){const W=canvas.clientWidth,H=canvas.clientHeight,l=localXY(e.clientX,e.clientY);return{x:clamp(Math.floor(ox+l.x/(W/p.w*zoom)),0,p.w-1),y:clamp(Math.floor(oy+l.y/(H/p.h*zoom)),0,p.h-1)}}
  function paintSegment(a,b,v){let f=current();for(const [x,y] of linePoints(a.x,a.y,b.x,b.y))f=set(f,x,y,v);p.frames[active]=f}
  function applyLock(){
    root.classList.toggle('bm-locked',locked);
    lockBtn.textContent=locked?'🔒':'🔓';lockBtn.classList.toggle('active',!locked);
    lockBtn.title=locked?'Bitmap bloccata: clicca per sbloccare e disegnare':'Bitmap sbloccata: clicca per bloccare';
    canvas.title=locked?'Bloccata · sblocca con il lucchetto per disegnare':'Disegna · Ctrl+Z per annullare';
    updateCursor();
  }
  lockBtn.onclick=()=>{locked=!locked;if(locked){bmUnlockedNodes.delete(n);drawing=false;start=null;preview=null;draw()}else bmUnlockedNodes.add(n);applyLock()};
  // Cambio colori: sostituisce una voce della palette con un'altra su tutti i frame (o solo sul corrente); funziona anche per le GIF importate
  let remapScope='all';
  function remapUsed(){const cnt=new Array(16).fill(0);for(const f of (remapScope==='all'?p.frames:[current()]))for(const ch of f)cnt[parseInt(ch,16)||0]++;return cnt}
  const hexOf=(r,g,b)=>'#'+[r,g,b].map(v=>Math.max(0,Math.min(255,Math.round(Number(v)||0))).toString(16).padStart(2,'0')).join('');
  const rgbOf=h=>{const m=/^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(h||'');return m?[parseInt(m[1],16),parseInt(m[2],16),parseInt(m[3],16)]:[0,0,0]};
  function colorEdit(i,hex){
    if(!editSnap)editSnap=snapshot();
    if(!Array.isArray(p.palette)||p.palette.length!==16)p.palette=palette.map(c=>String(c).toLowerCase());
    p.palette[0]='#000000';p.palette[i]=String(hex).toLowerCase();
    refreshColorBar();rowsSync.forEach(f=>f());draw();ngChanged();
  }
  function commitColorEdit(){
    if(editSnap){pushUndo(editSnap);editSnap=null}
    remapBusy=true;renderFrames();remapBusy=false;
  }
  function remapApply(map){
    const conv=f=>{let o='';for(const ch of f){const v=parseInt(ch,16)||0;o+=map[v]!==undefined?map[v].toString(16).toUpperCase():ch}return o};
    pushUndo();
    if(remapScope==='all')p.frames=p.frames.map(conv);else p.frames[active]=conv(current());
    remapBusy=true;renderFrames();remapBusy=false;draw();ngChanged();renderRemap();
  }
  function swBtn(idx,title,fn){const b=document.createElement('button');b.type='button';b.className='bm-pk'+(idx===0?' off':'');if(idx>0)b.style.background=pal()[idx]||'#000';b.title=title;b.onclick=fn;return b}
  function strip(label,items){const d=document.createElement('div');d.className='bm-remap-strip';const l=document.createElement('span');l.textContent=label;d.appendChild(l);items.forEach(x=>d.appendChild(x));return d}
  function renderRemap(){
    remapBox.replaceChildren();rowsSync=[];
    const head=document.createElement('div');head.className='bm-remap-head';
    const title=document.createElement('strong');title.textContent='Colori dell’animazione';
    const scope=document.createElement('select');
    [['all','Tutti i frame'],['one','Solo frame corrente']].forEach(([v,t])=>{const o=document.createElement('option');o.value=v;o.textContent=t;scope.appendChild(o)});
    scope.value=remapScope;scope.onchange=()=>{remapScope=scope.value;renderRemap()};
    const close=document.createElement('button');close.type='button';close.className='small';close.textContent='✕';close.title='Chiudi';close.onclick=()=>remapBox.classList.add('hidden');
    head.append(title,scope,close);remapBox.appendChild(head);
    const cnt=remapUsed();
    const used=[];for(let i=1;i<16;i++)if(cnt[i])used.push(i);
    // trasparente
    const sec=document.createElement('div');sec.className='bm-remap-sec';
    const st=document.createElement('strong');st.textContent=`Trasparente · ${cnt[0]} px`;sec.appendChild(st);
    sec.appendChild(strip('Scegli quale colore è trasparente:',used.map(i=>swBtn(i,`${i} · ${pal()[i]} → trasparente`,()=>remapApply({[i]:0})))));
    if(cnt[0]>0)sec.appendChild(strip('Riempi la trasparenza con:',Array.from({length:15},(_,k)=>k+1).map(i=>swBtn(i,`trasparente → ${i} · ${pal()[i]}`,()=>remapApply({0:i})))));
    remapBox.appendChild(sec);
    // un blocco per ogni colore usato
    const mk=name=>{const x=document.createElement('input');x.type='number';x.min=0;x.max=255;x.className='bm-rgb';x.title=name;x.placeholder=name;return x};
    for(const i of used){
      const row=document.createElement('div');row.className='bm-remap-sec';
      const line=document.createElement('div');line.className='bm-remap-row';
      const sw=document.createElement('input');sw.type='color';sw.className='bm-sw-in';sw.title='Modifica il colore';
      const lbl=document.createElement('small');lbl.textContent=`Colore ${i} · ${cnt[i]} px`;
      const R=mk('R'),G=mk('G'),B=mk('B');
      const sync=()=>{const c=pal()[i]||'#000000',[r,g,b]=rgbOf(c);sw.value=c;if(document.activeElement!==R)R.value=r;if(document.activeElement!==G)G.value=g;if(document.activeElement!==B)B.value=b};
      rowsSync.push(sync);
      sw.oninput=()=>colorEdit(i,sw.value);
      [R,G,B].forEach(x=>{x.oninput=()=>colorEdit(i,hexOf(R.value,G.value,B.value));x.onchange=commitColorEdit});
      sw.onchange=commitColorEdit;
      line.append(sw,lbl,R,G,B);row.appendChild(line);
      const targets=[swBtn(0,'trasparente',()=>remapApply({[i]:0}))];
      for(let t=1;t<16;t++)if(t!==i)targets.push(swBtn(t,`${t} · ${pal()[t]}`,()=>remapApply({[i]:t})));
      row.appendChild(strip('Sostituisci con:',targets));
      remapBox.appendChild(row);sync();
    }
    if(!used.length&&!cnt[0]){const e=document.createElement('small');e.textContent='Nessun pixel.';remapBox.appendChild(e)}
    const act=document.createElement('div');act.className='bm-remap-actions';
    const reset=document.createElement('button');reset.type='button';reset.className='small';reset.textContent='Ripristina palette globale';reset.disabled=!Array.isArray(p.palette);
    reset.onclick=()=>{if(!Array.isArray(p.palette))return;pushUndo();delete p.palette;refreshColorBar();draw();ngChanged();remapBusy=true;renderFrames();remapBusy=false;renderRemap()};
    act.appendChild(reset);remapBox.appendChild(act);
  }
  remapBtn.onclick=()=>{const open=remapBox.classList.contains('hidden');remapBox.classList.toggle('hidden',!open);if(open)renderRemap()};
  let last=null;
  canvas.addEventListener('contextmenu',e=>e.preventDefault());
  canvas.addEventListener('wheel',e=>{if(locked)return;e.preventDefault();e.stopPropagation();const l=localXY(e.clientX,e.clientY);setZoom(zoom*Math.pow(1.0025,-e.deltaY*(e.deltaMode===1?33:1)),l.x,l.y)},{passive:false});
  canvas.addEventListener('pointerdown',e=>{if(e.button!==0&&e.button!==1&&e.button!==2)return;if(locked&&e.button===0&&tool!=='pan'&&!spaceDown)return;e.preventDefault();canvas.focus({preventScroll:true});canvas.setPointerCapture(e.pointerId);if(e.button!==0||tool==='pan'||spaceDown){panning={sx:e.clientX,sy:e.clientY,ox0:ox,oy0:oy};updateCursor();return}const q=point(e);if(tool==='pick'){const v=get(current(),q.x,q.y);selectedColor=v;colors.querySelectorAll('button').forEach((x,k)=>x.classList.toggle('active',k===v));selectTool('pen');return}{const cv=get(current(),q.x,q.y);if(tool==='pen'&&cv>0&&cv===selectedColor)selectTool('erase');else if(tool==='erase'&&cv===0)selectTool('pen');}drawing=true;start=q;preview=q;strokeValue=tool==='erase'?0:selectedColor;last=q;strokeSnapshot=snapshot();if(tool==='pen'||tool==='erase'){paintSegment(q,q,strokeValue);draw()} });
  canvas.addEventListener('pointermove',e=>{if(panning){const W=canvas.clientWidth,H=canvas.clientHeight;const l=localXY(e.clientX,e.clientY);ox=panning.ox0-(e.clientX-panning.sx)/l.sx/(W/p.w*zoom);oy=panning.oy0-(e.clientY-panning.sy)/l.sy/(H/p.h*zoom);draw();return}if(!drawing)return;const q=point(e);if(tool==='pen'||tool==='erase'){if(last)paintSegment(last,q,strokeValue);last=q;draw()}else{preview=q;draw()}});
  const finish=e=>{if(panning){panning=null;updateCursor();return}if(!drawing)return;if(tool!=='pen'&&tool!=='erase'&&start&&preview){let f=current();for(const [x,y] of shapePixels(start,preview,tool))f=set(f,x,y,selectedColor);p.frames[active]=f;}drawing=false;start=null;preview=null;last=null;draw();if(strokeSnapshot){if(strokeSnapshot.w!==p.w||strokeSnapshot.h!==p.h||strokeSnapshot.frames.some((f,i)=>f!==p.frames[i]))pushUndo(strokeSnapshot);strokeSnapshot=null;}p.color=selectedColor;ngChanged()};
  canvas.addEventListener('pointerup',finish);canvas.addEventListener('pointercancel',finish);canvas.addEventListener('lostpointercapture',()=>{if(drawing||panning)finish()});
  function keepFocus(){if(!root.contains(document.activeElement))root.focus({preventScroll:true})}
  function goFrame(d){const n=Math.max(0,Math.min(p.frames.length-1,active+d));if(n===active)return;active=n;renderFrames();draw();keepFocus()}
  function renderFrames(){hist.active=active;framesBar.replaceChildren();inInput.max=outInput.max=p.frames.length;inInput.value=Math.min(Number(inInput.value)||1,p.frames.length);outInput.value=Math.min(Number(outInput.value)||p.frames.length,p.frames.length);
    const nav=document.createElement('div');nav.className='bm-frame-nav';
    const prev=document.createElement('button');prev.type='button';prev.textContent='◀';prev.className='bm-nav-arrow';prev.title='Frame precedente (←)';prev.disabled=active===0;prev.onclick=()=>goFrame(-1);nav.appendChild(prev);
    const count=document.createElement('small');count.className='bm-frame-count';count.textContent=`${active+1} / ${p.frames.length}`;nav.appendChild(count);
    const next=document.createElement('button');next.type='button';next.textContent='▶';next.className='bm-nav-arrow';next.title='Frame successivo (→)';next.disabled=active>=p.frames.length-1;next.onclick=()=>goFrame(1);nav.appendChild(next);
    const add=document.createElement('button');add.type='button';add.textContent='+';add.title='Aggiungi frame';add.onclick=()=>{pushUndo();p.frames.splice(active+1,0,blank());p.frame_durations.splice(active+1,0,100);active++;renderFrames();draw();ngChanged();keepFocus()};nav.appendChild(add);
    if(p.frames.length>1){const del=document.createElement('button');del.type='button';del.textContent='−';del.title='Elimina frame corrente (annullabile)';del.onclick=()=>{if(p.frames.length<=1)return;pushUndo();p.frames.splice(active,1);p.frame_durations.splice(active,1);active=Math.min(active,p.frames.length-1);renderFrames();draw();ngChanged();keepFocus()};nav.appendChild(del)}
    const strip=document.createElement('div');strip.className='bm-thumbs';
    const from=Math.max(0,active-3),to=Math.min(p.frames.length-1,active+3);
    for(let i=from;i<=to;i++){const b=document.createElement('button');b.type='button';b.className='bm-frame-thumb'+(i===active?' active':'');b.title=`Frame ${i+1} · ${p.frame_durations[i]||100} ms`;b.setAttribute('aria-label',`Frame ${i+1}`);const cv=document.createElement('canvas');cv.width=Math.min(p.w,24);cv.height=Math.min(p.h,24);const c=cv.getContext('2d');const scale=Math.min(cv.width/p.w,cv.height/p.h);for(let y=0;y<p.h;y++)for(let x=0;x<p.w;x++){const v=parseInt(p.frames[i][y*p.w+x]||'0',16);if(v){c.fillStyle=pal()[v]||'#fff';c.fillRect(Math.floor(x*scale),Math.floor(y*scale),Math.max(1,Math.ceil(scale)),Math.max(1,Math.ceil(scale)))} }const num=document.createElement('small');num.textContent=String(i+1);b.append(cv,num);b.onclick=()=>{active=i;renderFrames();draw();keepFocus()};strip.appendChild(b)}
    framesBar.append(nav,strip);
    const act=strip.querySelector('.active');if(act)strip.scrollLeft=act.offsetLeft-strip.clientWidth/2+act.offsetWidth/2;
    refreshUndo();if(!remapBusy&&!remapBox.classList.contains('hidden'))renderRemap();}
  gifInput.onchange=async()=>{
    const file=gifInput.files?.[0];if(!file)return;
    const oldText=importGif.textContent;
    let closed=false,reqId=0,timer=null,srcImg=null,drag=null;
    const el=(tag,cls,text)=>{const x=document.createElement(tag);if(cls)x.className=cls;if(text!=null)x.textContent=text;return x};
    const modal=el('div','bm-import-modal');
    const panel=el('div','bm-import-panel');panel.tabIndex=-1;panel.setAttribute('role','dialog');panel.setAttribute('aria-modal','true');
    const head=el('div','bm-import-head');const isPng=/\.png$/i.test(file.name)||file.type==='image/png';
    head.append(el('strong','',(isPng?'Importa PNG · ':'Importa GIF · ')+file.name));
    const body=el('div','bm-import-body');
    const actions=el('div','bm-import-actions');
    panel.append(head,body,actions);modal.append(panel);
    const row=(label,control)=>{const w=el('label','bm-import-row');w.append(el('span','',label),control);return w};
    const opts=(sel,list)=>{list.forEach(([v,l])=>{const o=document.createElement('option');o.value=v;o.textContent=l;sel.append(o)});return sel};
    const tw=document.createElement('input');tw.type='number';tw.min=1;tw.max=128;tw.value=Math.min(p.w,128);
    const th=document.createElement('input');th.type='number';th.min=1;th.max=128;th.value=Math.min(p.h,128);
    const fit=opts(document.createElement('select'),[['contain','Adatta · tutta l’immagine'],['cover','Riempi · scegli il ritaglio'],['stretch','Stira · deforma']]);
    const filter=opts(document.createElement('select'),[['lanczos','Lanczos · qualità'],['nearest','Nearest · pixel netti'],['box','Area · media']]);
    const dims=el('div','bm-import-dims');dims.append(row('Larghezza',tw),row('Altezza',th));
    // Immagine a un solo frame: si può metterla solo nel frame corrente (stesse misure della bitmap).
    const dest=opts(document.createElement('select'),[['all','Tutta la bitmap · sostituisce tutti i frame'],['frame',`Solo il frame corrente (${active+1} di ${p.frames.length})`]]);
    const destRow=row('Destinazione',dest);destRow.hidden=true;
    const toFrame=()=>!destRow.hidden&&dest.value==='frame';
    body.append(destRow,dims,row('Adattamento',fit),row('Filtro',filter));
    // Anteprime
    const previews=el('div','bm-import-previews');
    const col=(label)=>{const w=el('div','bm-import-col');const cv=document.createElement('canvas');w.append(el('small','',label),cv);previews.append(w);return cv};
    const oc=col('Originale');const ocLabel=oc.previousElementSibling;const rc=col('Risultato');body.append(previews);
    const status=el('small','bm-import-status','');body.append(status);
    // Ritaglio
    const cropBox=el('div','bm-import-crop');
    const cropHelp=el('small','bm-import-help');
    cropBox.append(el('strong','','Ritaglio'),cropHelp);
    const mkCrop=(label,a,b)=>{const r=el('label','bm-import-croprow');const rg=document.createElement('input');rg.type='range';rg.min=0;rg.max=100;rg.value=50;const out=document.createElement('output');const upd=()=>{const v=Number(rg.value);out.textContent=v===50?'centro':v===0?a:v===100?b:v+'%'};upd();r.append(el('span','',label),rg,out);cropBox.append(r);return {rg,upd}};
    const cx=mkCrop('Orizz.','sinistra','destra'),cy=mkCrop('Vert.','alto','basso');
    const cropBtns=el('div','bm-import-cropbtns');
    const useCover=el('button','','Usa “Riempi” per ritagliare');useCover.type='button';
    const centerBtn=el('button','','Centra');centerBtn.type='button';
    cropBtns.append(useCover,centerBtn);cropBox.append(cropBtns);body.append(cropBox);
    // Azioni
    const cancel=el('button','','Annulla');cancel.type='button';
    const confirm=el('button','primary','Importa');confirm.type='button';
    actions.append(cancel,confirm);
    document.body.append(modal);panel.focus({preventScroll:true});

    const fitBox=(w,h,mw=180,mh=140)=>{let s=Math.min(mw/w,mh/h);if(s>=1)s=Math.floor(s);return [Math.max(1,Math.round(w*s)),Math.max(1,Math.round(h*s))]};
    const dimsOk=()=>{const w=Number(tw.value),h=Number(th.value);return Number.isInteger(w)&&Number.isInteger(h)&&w>=1&&h>=1&&w<=128&&h<=128};
    // Frazione di originale che resta visibile in modalità “Riempi”
    const geometry=()=>{if(!srcImg||!dimsOk())return null;const nw=srcImg.naturalWidth,nh=srcImg.naturalHeight,w=Number(tw.value),h=Number(th.value);const s=Math.max(w/nw,h/nh);return{nw,nh,fw:Math.min(1,w/Math.max(1,Math.round(nw*s))),fh:Math.min(1,h/Math.max(1,Math.round(nh*s)))}};
    const drawOriginal=()=>{
      const g=geometry();if(!g)return;
      const cropOn=fit.value==='cover'&&(g.fw<.999||g.fh<.999);
      previews.classList.toggle('crop-on',cropOn);
      const [dw,dh]=cropOn?fitBox(g.nw,g.nh,400,280):fitBox(g.nw,g.nh);oc.width=dw;oc.height=dh;
      const c=oc.getContext('2d');c.imageSmoothingEnabled=false;c.clearRect(0,0,dw,dh);c.drawImage(srcImg,0,0,dw,dh);
      ocLabel.textContent=cropOn?'Originale · trascina il riquadro verde':'Originale';
      if(!cropOn)return;
      const rx=Math.round((1-g.fw)*cx.rg.value/100*dw),ry=Math.round((1-g.fh)*cy.rg.value/100*dh),rw=Math.round(g.fw*dw),rh=Math.round(g.fh*dh);
      c.fillStyle='rgba(0,0,0,.68)';c.fillRect(0,0,dw,ry);c.fillRect(0,ry+rh,dw,dh-ry-rh);c.fillRect(0,ry,rx,rh);c.fillRect(rx+rw,ry,dw-rx-rw,rh);
      c.strokeStyle='#39c98a';c.lineWidth=2;c.strokeRect(rx+1,ry+1,Math.max(1,rw-2),Math.max(1,rh-2));
      c.fillStyle='#39c98a';const hs=Math.min(8,Math.max(4,Math.floor(Math.min(rw,rh)/4)));
      [[rx,ry],[rx+rw-hs,ry],[rx,ry+rh-hs],[rx+rw-hs,ry+rh-hs]].forEach(([x,y])=>c.fillRect(x,y,hs,hs));
      const mx=rx+rw/2,my=ry+rh/2;c.strokeStyle='rgba(57,201,138,.9)';c.lineWidth=1.5;c.beginPath();c.moveTo(mx-7,my);c.lineTo(mx+7,my);c.moveTo(mx,my-7);c.lineTo(mx,my+7);c.stroke();
    };
    const updateCropUi=()=>{
      const g=geometry(),cover=fit.value==='cover';
      const xOk=!!(cover&&g&&g.fw<.999),yOk=!!(cover&&g&&g.fh<.999);
      cx.rg.disabled=!xOk;cy.rg.disabled=!yOk;cropBox.classList.toggle('off',!cover);
      useCover.hidden=cover;centerBtn.hidden=!cover;
      if(!cover)cropHelp.textContent='Con “Adatta” e “Stira” non viene tagliato nulla. Per ritagliare scegli “Riempi”.';
      else if(!g)cropHelp.textContent='';
      else if(!xOk&&!yOk)cropHelp.textContent='Nessun ritaglio: l’originale ha già le stesse proporzioni del risultato.';
      else cropHelp.textContent=`«Riempi»: l’immagine viene ingrandita fino a coprire ${tw.value}×${th.value} e ciò che esce ${xOk?'a sinistra o a destra':'in alto o in basso'} viene tagliato. Il riquadro verde sull’originale è la parte che resta: trascinalo, oppure clicca un punto dell’originale per centrarlo lì (i cursori servono per la regolazione fine).`;
      oc.style.cursor=(xOk||yOk)?'move':'default';
      drawOriginal();
    };
    const drawResult=(data)=>{const w=data.width,h=data.height,frame=data.frames[0];rc.width=w;rc.height=h;const [dw]=fitBox(w,h);rc.style.width=dw+'px';rc.style.height='auto';const c=rc.getContext('2d');c.clearRect(0,0,w,h);for(let y=0;y<h;y++)for(let x=0;x<w;x++){const ix=parseInt(frame[y*w+x]||'0',16);if(ix){c.fillStyle=pal()[ix]||'#fff';c.fillRect(x,y,1,1)}}};
    const makeGifForm=(preview)=>{const fd=new FormData();fd.append('file',file);fd.append('palette_json',JSON.stringify(pal()));fd.append('target_width',String(tw.value));fd.append('target_height',String(th.value));fd.append('fit_mode',fit.value);fd.append('resample',filter.value);fd.append('crop_x',cx.rg.value);fd.append('crop_y',cy.rg.value);if(preview)fd.append('preview_only','1');return fd};
    const refreshPreview=async()=>{
      if(!dimsOk()){status.textContent='Larghezza e altezza devono essere tra 1 e 128.';return}
      const id=++reqId;status.textContent='Anteprima in corso…';
      try{const res=await fetch('/api/bitmap/import-image',{method:'POST',body:makeGifForm(true)});const data=await res.json().catch(()=>({}));if(closed||id!==reqId)return;if(!res.ok)throw new Error(data.detail||'Anteprima non disponibile');if(!data.frames?.length)throw new Error('L’immagine non contiene frame');drawResult(data);destRow.hidden=!((data.source_frames||1)===1&&p.frames.length>1);{const src=data.source_frames||1,n=Math.min(src,data.limit||src);status.textContent=(n<src?`Verranno importati ${n} frame su ${src} (limite per ${data.width}×${data.height})`:`Verranno importati ${n} frame`)+` · ${data.width}×${data.height}`}}
      catch(err){if(closed||id!==reqId)return;status.textContent='⚠ '+(err.message||String(err))}
    };
    const schedule=()=>{clearTimeout(timer);timer=setTimeout(refreshPreview,300)};
    const url=URL.createObjectURL(file);srcImg=new Image();
    srcImg.onload=()=>{URL.revokeObjectURL(url);updateCropUi()};srcImg.onerror=()=>{URL.revokeObjectURL(url);srcImg=null};srcImg.src=url;

    [tw,th].forEach(i=>i.oninput=()=>{updateCropUi();schedule()});
    fit.onchange=()=>{updateCropUi();schedule()};filter.onchange=schedule;
    dest.onchange=()=>{const f=dest.value==='frame';if(f){tw.value=p.w;th.value=p.h}tw.disabled=th.disabled=f;updateCropUi();schedule()};
    cx.rg.oninput=cy.rg.oninput=()=>{cx.upd();cy.upd();drawOriginal();schedule()};
    centerBtn.onclick=()=>{cx.rg.value=50;cy.rg.value=50;cx.upd();cy.upd();drawOriginal();schedule()};
    useCover.onclick=()=>{fit.value='cover';updateCropUi();schedule()};
    // Trascinamento del riquadro di ritaglio sull’originale
    oc.addEventListener('pointerdown',e=>{const g=geometry();if(!g||fit.value!=='cover'||(g.fw>=.999&&g.fh>=.999))return;e.preventDefault();oc.setPointerCapture(e.pointerId);const r=oc.getBoundingClientRect();const px=(e.clientX-r.left)/r.width,py=(e.clientY-r.top)/r.height;
      let lx=(1-g.fw)*cx.rg.value/100,ly=(1-g.fh)*cy.rg.value/100;
      if(px<lx||px>lx+g.fw||py<ly||py>ly+g.fh){ // clic fuori dal riquadro: lo centra sul punto cliccato
        if(g.fw<.999){lx=Math.max(0,Math.min(1-g.fw,px-g.fw/2));cx.rg.value=Math.round(lx/(1-g.fw)*100)}
        if(g.fh<.999){ly=Math.max(0,Math.min(1-g.fh,py-g.fh/2));cy.rg.value=Math.round(ly/(1-g.fh)*100)}
        cx.upd();cy.upd();drawOriginal();schedule();lx=(1-g.fw)*cx.rg.value/100;ly=(1-g.fh)*cy.rg.value/100}
      drag={px,py,lx,ly};oc.style.cursor='grabbing'});
    oc.addEventListener('pointermove',e=>{if(!drag)return;const g=geometry();if(!g)return;const r=oc.getBoundingClientRect();const px=(e.clientX-r.left)/r.width,py=(e.clientY-r.top)/r.height;
      if(g.fw<.999)cx.rg.value=Math.round(Math.max(0,Math.min(1-g.fw,drag.lx+px-drag.px))/(1-g.fw)*100);
      if(g.fh<.999)cy.rg.value=Math.round(Math.max(0,Math.min(1-g.fh,drag.ly+py-drag.py))/(1-g.fh)*100);
      cx.upd();cy.upd();drawOriginal();schedule()});
    const endDrag=()=>{if(!drag)return;drag=null;oc.style.cursor='move'};oc.addEventListener('pointerup',endDrag);oc.addEventListener('pointercancel',endDrag);

    const close=()=>{closed=true;clearTimeout(timer);modal.remove();gifInput.value=''};
    cancel.onclick=close;
    modal.addEventListener('pointerdown',e=>{if(e.target===modal)close()});
    modal.addEventListener('keydown',e=>{if(e.key==='Escape'){e.preventDefault();e.stopPropagation();close()}});
    updateCropUi();refreshPreview();
    confirm.onclick=async()=>{
      if(!dimsOk()){alert('Inserisci dimensioni comprese tra 1 e 128');return}
      clearTimeout(timer);reqId++;
      confirm.disabled=true;cancel.disabled=true;confirm.textContent='Importazione…';importGif.disabled=true;importGif.textContent='Importazione…';
      try{
        const res=await fetch('/api/bitmap/import-image',{method:'POST',body:makeGifForm(false)});const data=await res.json();if(!res.ok)throw new Error(data.detail||'Importazione non riuscita');if(!data.frames?.length)throw new Error('L’immagine non contiene frame');
        if(toFrame()&&data.width===p.w&&data.height===p.h){pushUndo();remapBox.classList.remove('hidden');p.frames[active]=data.frames[0];renderFrames();draw();ngChanged();hint.textContent=`Immagine importata nel frame ${active+1}`;close();return}
        pushUndo();remapBox.classList.remove('hidden');p.w=data.width;p.h=data.height;layoutCanvas();p.frames=data.frames;p.frame_durations=data.durations||data.frames.map(()=>100);active=0;wIn.value=p.w;hIn.value=p.h;inInput.value=1;outInput.value=p.frames.length;canvas.style.aspectRatio=`${p.w}/${p.h}`;renderFrames();draw();ngChanged();hint.textContent=(data.source_frames>data.count?`Importati ${data.count} frame su ${data.source_frames} (gli altri superano il limite)`:`Importati ${data.count} frame`)+` · ${p.w}×${p.h} · durate originali`;close();
      }catch(err){alert(err.message||String(err));confirm.disabled=false;cancel.disabled=false;confirm.textContent='Riprova'}finally{importGif.disabled=false;importGif.textContent=oldText}
    };
  };
  trimBtn.onclick=()=>{let a=clamp(inInput.value,1,p.frames.length)-1,b=clamp(outInput.value,1,p.frames.length)-1;if(a>b){[a,b]=[b,a]}if(a===0&&b===p.frames.length-1)return;pushUndo();p.frames=p.frames.slice(a,b+1);p.frame_durations=p.frame_durations.slice(a,b+1);active=Math.max(0,Math.min(active-a,p.frames.length-1));inInput.value=1;outInput.value=p.frames.length;renderFrames();draw();ngChanged()};
  resizeBtn.onclick=()=>{const nw=clamp(wIn.value,1,128),nh=clamp(hIn.value,1,128);if(nw===p.w&&nh===p.h)return;pushUndo();p.frames=p.frames.map(old=>{let f='0'.repeat(nw*nh);for(let y=0;y<Math.min(p.h,nh);y++)for(let x=0;x<Math.min(p.w,nw);x++)f=f.slice(0,y*nw+x)+old[y*p.w+x]+f.slice(y*nw+x+1);return f});p.w=nw;p.h=nh;wIn.value=nw;hIn.value=nh;layoutCanvas();draw();ngChanged()};
  if(typeof ResizeObserver!=='undefined'){new ResizeObserver(()=>draw()).observe(canvas);new ResizeObserver(()=>layoutCanvas()).observe(stage)}
  renderFrames();draw();applyLock();return root;
}
function buildNode(n){
  const t=NG_TYPES[n.type]; n.params=n.params||{};
  const el=document.createElement('div');
  let cls = 'node';
  if(n.type==='time') cls += ' time';
  else if(n.type==='random') cls += ' random';
  else if(n.type==='value') cls += ' value';
  else if(n.type==='width') cls += ' width';
  else if(n.type==='math') cls += ' math';
  else if(n.type==='fmt') cls += ' fmt';
  else if(n.type==='if') cls += ' if';
  else if(n.type==='external') cls += ' external';
  else if(n.type==='ha') cls += ' ha';
  else if(n.type==='algo') cls += ' algo';
  else if(n.type==='progress') cls += ' time';
  else if(n.type==='tr_from'||n.type==='tr_to') cls += ' ' + n.type;
  else if(NG_MOD_TYPES.includes(n.type)) cls += ' ' + n.type;
  el.className=cls;
  if(n.collapsed) el.classList.add('collapsed');
  el.dataset.id=n.id;
  el.style.left=(n.x+NG_OX)+'px';el.style.top=(n.y+NG_OY)+'px';
  el.style.zIndex = ++ngZTop;
  el.addEventListener('pointerdown', ()=>bringToFront(el), true);

  const hd=document.createElement('div');hd.className='hd';
  const ttl=document.createElement('span');
  ttl.className='ttl';
  ttl.textContent=n.name||t.title;
  if(n.name) ttl.dataset.noTranslate='1'; else delete ttl.dataset.noTranslate;
  ttl.title=n.name?`${t.title} · doppio clic per rinominare`:'Doppio clic per rinominare';
  const actions = document.createElement('div');
  actions.style.display='flex'; actions.style.gap='4px'; actions.style.marginLeft='8px';
  const dup=document.createElement('button');dup.type='button';dup.textContent='⧉';dup.title='Duplica nodo';dup.onclick=()=>duplicateNode(n.id);
  const del=document.createElement('button');del.type='button';del.textContent='✕';del.title='Elimina';del.onclick=()=>removeNode(n.id);
  const ren=document.createElement('button');ren.type='button';ren.textContent='✎';ren.title='Rinomina';ren.onclick=()=>startRename(n,ttl,t);
  const tg=document.createElement('button');tg.type='button';tg.className='tg';
  tg.textContent=n.collapsed?'▸':'▾';tg.title=n.collapsed?'Espandi':'Comprimi';
  tg.onclick=()=>{
    n.collapsed=!n.collapsed; if(!n.collapsed) delete n.collapsed;
    el.classList.toggle('collapsed',!!n.collapsed);
    tg.textContent=n.collapsed?'▸':'▾'; tg.title=n.collapsed?'Espandi':'Comprimi';
    layoutPorts(); drawWires(); ngDirtyOnly();
  };
  hd.addEventListener('dblclick',e=>{ if(e.target.closest&&e.target.closest('button,input')) return; startRename(n,ttl,t); });
  actions.append(tg, ren, dup, del); hd.append(ttl);
  if(t.readout){
    const hv=document.createElement('span');hv.className='hdval';hv.dataset.wid=n.id;hv.dataset.unit=t.unit||'';
    hv.dataset.noTranslate='1';hv.textContent=readoutText(n.id,t.unit);hd.appendChild(hv);
  }
  hd.appendChild(actions);

  const port=document.createElement('div');
  if(n.type==='time'||n.type==='progress'){ port.className='port o time-out'; port.title='Trascina sulle porte blu'; }
  else if(n.type==='random'){ port.className='port o random-out'; port.title='Trascina sulle porte blu'; }
  else if(n.type==='value'){ port.className='port o value-out'; port.title='Trascina sulle porte blu'; }
  else if(n.type==='width'){ port.className='port o width-out'; port.title='Trascina sulle porte blu'; }
  else if(n.type==='math'){ port.className='port o math-out'; port.title='Trascina sulle porte blu'; }
  else if(n.type==='fmt'){ port.className='port o fmt-out'; port.title='Testo · trascinalo sul Testo di un nodo Testo o su A, B, C di un altro Formato'; }
  else if(n.type==='external'){ port.className='port o external-out'; port.title='Valore globale · trascina sulle porte blu'; }
  else if(n.type==='ha'){ port.className='port o external-out ha-out'; port.title='Valore del sensore · trascina sulle porte blu'; }
  else{ port.className='port o'; port.title='Trascina sull\'Uscita o su una porta'; }
  port.title+=' · doppio clic: scollega';
  port.onpointerdown=e=>startLink(e,n.id);
  port.ondblclick=e=>{e.stopPropagation();unlinkOutput(n.id)};
  el.appendChild(port);
  if(n.type==='if'||n.type==='for'){   // uscita numerica, sotto quella grafica
    const vp=n.type==='if'?'v':'i';
    const op=document.createElement('div');op.className='port o algo-value-out if-value-out';op.dataset.port=vp;
    op.title=n.type==='if'?'Uscita numerica: valore se vera o se falsa · trascina sulle porte blu':'Uscita i: il valore del giro in corso · trascinala sulle porte blu dei nodi da ripetere';op.style.top='34px';
    op.title+=' · doppio clic: scollega';
    op.onpointerdown=e=>startLink(e,n.id,vp);op.ondblclick=e=>{e.stopPropagation();unlinkOutput(n.id,vp)};el.appendChild(op);
  }
  if(n.type==='algo'){
    ['1','2'].forEach((outPort,idx)=>{
      const op=document.createElement('div');op.className='port o algo-value-out';op.dataset.port=outPort;
      op.title=`Uscita numerica out${outPort}`;op.style.top=(34+idx*22)+'px';op.style.background='#e879f9';
      op.title+=' · doppio clic: scollega';
      op.onpointerdown=e=>startLink(e,n.id,outPort);op.ondblclick=e=>{e.stopPropagation();unlinkOutput(n.id,outPort)};
      const tag=document.createElement('span');tag.className='algo-port-label';tag.textContent=outPort;op.appendChild(tag);el.appendChild(op);
    });
  }

  const bd=document.createElement('div');bd.className='bd';
  if(n.type==='if'){                   // righe a cui si allineano gli ingressi grafici e l'uscita numerica
    const rows=document.createElement('div');rows.className='if-rows wide';
    [['si','sì','grafica se vera'],['no','no','grafica se falsa']].forEach(([p,tag,txt])=>{
      const r=document.createElement('div');r.dataset.inrow=p;
      const b=document.createElement('b');b.textContent=tag;r.append(b,' ');
      const s=document.createElement('span');s.textContent=txt;r.appendChild(s);rows.appendChild(r);
    });
    const o=document.createElement('div');o.className='if-outrow';o.dataset.outrow='v';o.textContent='uscita numerica';rows.appendChild(o);
    bd.appendChild(rows);
  }
  if(n.type==='for'){                  // righe a cui si allineano l'ingresso grafico e l'uscita i
    const rows=document.createElement('div');rows.className='if-rows for-rows wide';
    const r=document.createElement('div');r.dataset.inrow='in';
    const b=document.createElement('b');b.textContent='in';r.append(b,' ');
    const sp=document.createElement('span');sp.textContent='grafica da ripetere';r.appendChild(sp);rows.appendChild(r);
    const o=document.createElement('div');o.className='if-outrow';o.dataset.outrow='i';o.textContent='i = giro in corso';rows.appendChild(o);
    bd.appendChild(rows);
  }
  if(t.readout){
    const r=document.createElement('div');r.className='wval';r.dataset.wid=n.id;r.dataset.unit=t.unit||'';
    r.dataset.noTranslate='1';r.textContent=readoutText(n.id,t.unit);bd.appendChild(r);
  }
  if(t.script){
    const w=document.createElement('div');w.className='wide';
    const b=document.createElement('button');b.type='button';b.className='small algo-edit';b.textContent='✎ Modifica script (Python)';
    b.onclick=()=>openAlgoEditor(n.id);
    const info=document.createElement('div');info.className='algo-info';info.dataset.algoInfo=n.id;info.textContent=algoInfoText(n);
    const outs=document.createElement('div');outs.style.cssText='display:grid;grid-template-columns:1fr 1fr;gap:5px;margin-top:5px';
    ['1','2'].forEach(k=>{const v=document.createElement('div');v.className='wval';v.dataset.wid=n.id+'.'+k;v.textContent='out'+k+': '+readoutText(n.id+'.'+k,'');outs.appendChild(v)});
    const st=document.createElement('div');st.className='algo-status';st.dataset.algoStatus=n.id;
    st.textContent=ngAlgoErr[n.id]?'⚠ '+ngAlgoErr[n.id]:'';
    w.append(b,info,outs,st);bd.appendChild(w);
  }
  (t.txt||[]).forEach(([k,lb,max])=>{
    const i=document.createElement('input');i.type='text';i.maxLength=max;i.value=n.params[k]??'';i.dataset.port=k;
    const boundLink=t.bind&&t.bind.includes(k)?(ng.graph.links.find(l=>l.to===n.id&&l.to_port===k)||null):null;
    if(boundLink){
      i.dataset.bind=boundLink.from_port?`${boundLink.from}.${boundLink.from_port}`:boundLink.from;
      i.readOnly=true;i.classList.add('bound-input');i.title='Testo controllato dal nodo '+boundLink.from;
      const source=ng.graph.nodes.find(x=>x.id===boundLink.from);
      if(source){
        const v=valueAt(boundLink.from_port?`${source.id}.${boundLink.from_port}`:source.id);
        if(v!==undefined)i.value=String(v);
        i.title='Testo controllato dal nodo '+nodeLabel(source);
      }
    }
    i.oninput=()=>{n.params[k]=i.value;ngChanged()};
    const f=mkField(lb,i,true);
    if(n.type==='ha')haFieldSetup(n,k,i,f);
    if(n.type==='fmt'&&k==='fmt'){
      i.spellcheck=false;i.autocomplete='off';i.dataset.noTranslate='1';
      const h=document.createElement('div');h.className='if-help';
      h.textContent='%d intero · %.1f decimale · %02d con zeri · %s testo · %% = % · A, B, C nell’ordine (o %1$d, %2$d, %3$d)';
      f.append(h);
    }
    if(n.type==='if'&&k==='cond'){
      i.spellcheck=false;i.autocomplete='off';i.dataset.noTranslate='1';
      const h=document.createElement('div');h.className='if-help';
      h.textContent='A, B, t (secondi), k (frame) · es. A > B, t >= 3, A > 5 and B != 0';
      const st=document.createElement('div');st.className='if-state';st.dataset.cond=n.id;st.textContent='—';
      f.append(h,st);
    }
    if(t.bind&&t.bind.includes(k)&&!boundLink) kfField(n,k,i,f);
    if(boundLink){
      const lbl=f.querySelector('label');lbl.style.display='flex';lbl.style.alignItems='center';lbl.style.justifyContent='space-between';
      const btn=document.createElement('button');btn.type='button';btn.className='unbind';btn.textContent='✕';btn.title='Scollega';
      btn.onclick=ev=>{ev.preventDefault();ev.stopPropagation();removeBind(n.id,k)};lbl.appendChild(btn);
    }
    bd.appendChild(f);
  });
  (t.sel||[]).forEach(([k,lb,optsDef])=>{
    const opts=typeof optsDef==='function'?optsDef(n):optsDef;
    const s=document.createElement('select');
    opts.forEach(([v,x])=>{const o=document.createElement('option');o.value=v;o.textContent=x;s.appendChild(o)});
    s.value=n.params[k]??opts[0][0];
    s.onchange=()=>{
      if(k==='anim_id'&&n.type==='animation'){
        const id=Number(s.value)||0; n.params.anim_id=id;
        n.params.anim_name=(animations.find(a=>Number(a.id)===id)||{}).name||'';
      } else if(k==='graph_id'&&n.type==='subgraph'){
        const id=Number(s.value)||0; n.params.graph_id=id;
        n.params.graph_name=(anyGraph(id)||{}).name||'';
      } else if(k==='font'){
        const f=fontsList.find(x=>String(x.id)===s.value);n.params.font=s.value;
        if(f&&!f.builtin)n.params.font_name=f.name;else delete n.params.font_name;
      } else n.params[k]=s.value;
      ngChanged();
      if(k==='modo'&&(n.type==='subgraph'||n.type==='animation'||n.type==='bitmap')){
        const nodeEl=document.querySelector(`#ngInner .node[data-id="${n.id}"]`);
        if(nodeEl) nodeEl.querySelectorAll('.color-param').forEach(el2=>el2.classList.toggle('hidden-param', s.value!=='mono'));
      }
      if(k==='color_mode' && n.type==='repeat'){
        const nodeEl=document.querySelector(`#ngInner .node[data-id="${n.id}"]`);
        if(nodeEl){ nodeEl.querySelectorAll('.color-param').forEach(el2=>{
          el2.classList.toggle('hidden-param', s.value==='original');
        });}
      }
    };
    const sf=mkField(lb,s,opts.length>2);
    if(n.type==='ha'&&k==='cred'){                 // la connessione viene prima di entità e attributo
      s.querySelectorAll('option').forEach(o=>{if(o.value!=='0')o.dataset.noTranslate='1'});
      bd.insertBefore(sf,bd.firstChild);
      if(!credentials.some(c=>c.type==='homeassistant')){
        const h=document.createElement('div');h.className='ha-help';h.textContent='Aggiungi una connessione Home Assistant in ⚙ Impostazioni → Credenziali.';sf.appendChild(h);
      }
    }else bd.appendChild(sf);
  });
  (t.num||[]).forEach(([k,lb,min,max])=>{
    const i=document.createElement('input');i.type='number';i.min=min;i.max=max;i.value=n.params[k]??0;
    i.dataset.port=k;
    const isFloat=isFloatPort(n.type,k);
    if(isFloat){ i.step='any'; i.dataset.float='1'; }
    let boundLink=null;
    if(t.bind && t.bind.includes(k)){
      boundLink=ng.graph.links.find(l=>l.to===n.id && l.to_port===k) || null;
      if(boundLink){
        i.dataset.bind=boundLink.from_port?`${boundLink.from}.${boundLink.from_port}`:boundLink.from;
        i.readOnly=true; i.classList.add('bound-input');
        i.title='Controllato dal nodo '+boundLink.from;
        const vn=ng.graph.nodes.find(x=>x.id===boundLink.from);
        if(vn){
          if(vn.type==='fmt') i.type='text';   // il Formato produce testo
          i.title='Controllato dal nodo '+nodeLabel(vn);
          const _fps = Math.min(30, Math.max(1, Number($('ngFps').value) || 8));
          const [_w,_h] = $('ngSize').value.split('x').map(Number);
          const _v = (NG_CALC_TYPES.includes(vn.type)||NG_EXTERNAL_TYPES.includes(vn.type)) ? valueAt(boundLink.from_port?`${vn.id}.${boundLink.from_port}`:vn.id) : evalValueJS(vn, (performance.now()-ngTimeOrigin)/1000, _fps, _w, _h);
          if(_v!==undefined) i.value = bindShown(_v, isFloat);
        }
      }
    }
    i.onchange=()=>{ const raw=isFloat?parseFloat(i.value):parseInt(i.value,10); const v=Math.min(max,Math.max(min,raw||0)); i.value=v;n.params[k]=v;ngChanged(); if(n.type==='algo') refreshAlgoInfo(n.id); };
    const f=mkField(lb,i,true);
    if((n.type==='value' && k==='v') || (t.bind && t.bind.includes(k) && !boundLink)) kfField(n,k,i,f);
    if(k==='color_start' || k==='color_step'){
      f.classList.add('color-param');
      if(n.type==='repeat' && n.params.color_mode==='original') f.classList.add('hidden-param');
    }
    if(boundLink){
      const lbl=f.querySelector('label');
      lbl.style.display='flex';lbl.style.alignItems='center';lbl.style.justifyContent='space-between';
      const btn=document.createElement('button');
      btn.type='button';btn.className='unbind';btn.textContent='✕';btn.title='Scollega';
      btn.onclick=(ev)=>{ev.preventDefault();ev.stopPropagation();removeBind(n.id,k)};
      lbl.appendChild(btn);
    }
    bd.appendChild(f);
  });
  if(t.rep){
    const rep=[['nx','N.x',1,32],['ny','N.y',1,32],['dx','Δx',-256,256],['dy','Δy',-256,256]];
    rep.forEach(([k,lb,min,max])=>{
      const i=document.createElement('input');i.type='number';i.min=min;i.max=max;
      i.value=n.params[k]??(k==='nx'||k==='ny'?1:1);
      i.onchange=()=>{ const v=Math.min(max,Math.max(min,parseInt(i.value,10)||0)); i.value=v;n.params[k]=v;ngChanged(); };
      bd.appendChild(mkField(lb,i,true));
    });
  }
  (t.chk||[]).forEach(([k,lb])=>{
    const w=document.createElement('label');w.className='check wide';
    const c=document.createElement('input');c.type='checkbox';c.checked=!!n.params[k];
    c.onchange=()=>{n.params[k]=c.checked;ngChanged()};
    w.append(c,' '+lb);bd.appendChild(w);
  });
  if(n.type==='bitmap') bd.appendChild(mkField('PIXEL ART (max 128×128)', createBitmapEditor(n), true));
  if(n.type==='ha'){   // ultima lettura o errore, aggiornato a ogni anteprima
   const st=document.createElement('div');st.className='ha-state';st.dataset.ha=n.id;st.textContent='—';bd.appendChild(st);refreshHaState(n.id)}
  if(t.color){
    const cf=mkField(t.colorLabel||'COLORE (PALETTE)',colorPicker(n,'color'),true);
    if(n.type==='subgraph'||n.type==='animation'||n.type==='bitmap'){ cf.classList.add('color-param'); if((n.params.modo||'color')!=='mono') cf.classList.add('hidden-param'); }
    bd.appendChild(cf);
  }
  if(t.colors){
    const row=document.createElement('div');row.className='wide';
    row.style.display='grid';row.style.gridTemplateColumns='1fr 1fr';row.style.gap='6px';
    row.append(mkField(t.colors[0],colorPicker(n,'color_a')),mkField(t.colors[1],colorPicker(n,'color_b')));
    bd.appendChild(row);
  }

  const rngRow = document.createElement('div');
  rngRow.className='wide';
  rngRow.style.cssText='margin-top:6px;padding-top:6px;border-top:1px solid #2d3a4b;display:grid;grid-template-columns:1fr 1fr;gap:6px;';
  const rfWrap = document.createElement('div');
  const rfLbl = document.createElement('label'); rfLbl.textContent='DA (s)';
  const rfInp = document.createElement('input'); rfInp.type='number'; rfInp.min=0; rfInp.max=3600;
  rfInp.value = n.params.range_from ?? 0;
  rfInp.onchange = () => { const v=Math.max(0,parseInt(rfInp.value,10)||0); rfInp.value=v; n.params.range_from=v; ngChanged(); };
  rfWrap.append(rfLbl, rfInp);
  const rtWrap = document.createElement('div');
  const rtLbl = document.createElement('label'); rtLbl.textContent='A (s)';
  const rtInp = document.createElement('input'); rtInp.type='number'; rtInp.min=0; rtInp.max=3600;
  rtInp.value = n.params.range_to ?? 0;
  rtInp.onchange = () => { const v=Math.max(0,parseInt(rtInp.value,10)||0); rtInp.value=v; n.params.range_to=v; ngChanged(); };
  rtWrap.append(rtLbl, rtInp);
  rngRow.append(rfWrap, rtWrap);
  bd.appendChild(rngRow);

  el.appendChild(hd);el.appendChild(bd);

  let inportIdx = 0;
  (t.ins||[]).forEach((pname)=>{
    const pp=document.createElement('div');
    pp.className='port i dyn inport';
    pp.style.top=(16 + inportIdx*22) + 'px';
    pp.dataset.for=n.id;pp.dataset.port=pname;
    pp.title=n.type==='if'?(pname==='si'?'Grafica se la condizione è vera':'Grafica se la condizione è falsa'):n.type==='for'?'Grafica da ridisegnare a ogni giro (collega la i ai suoi parametri)':`Ingresso ${pname.toUpperCase()}`;
    if(ng.graph.links.some(l=>l.to===n.id && l.to_port===pname)) pp.classList.add('bound');
    pp.addEventListener('pointerdown',ev=>{ev.stopPropagation();bringToFront(el)});
    pp.ondblclick=()=>{
      const before=ng.graph.links.length;
      ng.graph.links=ng.graph.links.filter(l=>!(l.to===n.id && l.to_port===pname));
      if(ng.graph.links.length!==before) relinked();
    };
    el.appendChild(pp); inportIdx++;
  });

  (t.bind||[]).forEach((pname)=>{
    const pp=document.createElement('div');
    pp.className='port i dyn'; pp.style.top='0px';
    pp.dataset.for=n.id;pp.dataset.port=pname;
    pp.title=`Ingresso ${pname}`;
    if(ng.graph.links.some(l=>l.to===n.id && l.to_port===pname)) pp.classList.add('bound');
    pp.addEventListener('pointerdown', ev=>{ev.stopPropagation();bringToFront(el)});
    pp.ondblclick=()=>removeBind(n.id,pname);
    el.appendChild(pp);
  });

  dragNode(hd,n,el);
  return el;
}

function buildOut(){
  const o=ng.graph.out,el=document.createElement('div');el.className='node out';el.dataset.id='out';
  el.style.left=(o.x+NG_OX)+'px';el.style.top=(o.y+NG_OY)+'px';
  el.style.zIndex = ++ngZTop;
  el.addEventListener('pointerdown', ()=>bringToFront(el), true);
  const hd=document.createElement('div');hd.className='hd';hd.innerHTML='<span>USCITA</span>';
  const port=document.createElement('div');port.className='port i';
  const bd=document.createElement('div');bd.className='bd';
  const lbl=document.createElement('label');lbl.className='wide';lbl.textContent='STRATI (DAL FONDO ALLA CIMA)';bd.appendChild(lbl);
  const layers=ng.graph.links.filter(l=>l.to==='out');
  if(!layers.length){const p=document.createElement('div');p.className='muted wide';p.textContent='Nessun nodo collegato.';bd.appendChild(p)}
  layers.forEach((l,i)=>{
    const n=ng.graph.nodes.find(x=>x.id===l.from);if(!n)return;
    const r=document.createElement('div');r.className='layer wide';
    const s=document.createElement('span');s.textContent=`${i+1}. ${nodeSummary(n)}`;s.dataset.nid=n.id;s.dataset.idx=i+1;s.dataset.noTranslate='1';
    const up=document.createElement('button');up.type='button';up.textContent='↑';up.onclick=()=>moveLayer(l,-1);
    const dn=document.createElement('button');dn.type='button';dn.textContent='↓';dn.onclick=()=>moveLayer(l,1);
    const x=document.createElement('button');x.type='button';x.textContent='✕';x.title='Scollega';x.onclick=()=>{ng.graph.links=ng.graph.links.filter(k=>k!==l);relinked()};
    r.append(s,up,dn,x);bd.appendChild(r);
  });
  el.append(hd,port,bd);dragNode(hd,o,el);
  return el;
}

/* ---- Selezione multipla, trascinamento di gruppo e scorrimento automatico ---- */
function ngPosOf(id){ return id==='out' ? ng.graph.out : ng.graph.nodes.find(n=>n.id===id); }
function ngNodeEl(id){ return document.querySelector(`#ngInner .node[data-id="${id}"]`); }
function ngWorldAt(clientX,clientY){
  const r=$('ngWrap').getBoundingClientRect();
  return {x:(clientX-r.left-ngTx)/ngScale, y:(clientY-r.top-ngTy)/ngScale};
}
function applySelection(){
  if(!ng.graph){ ngSel.clear(); return; }
  for(const id of [...ngSel]) if(!ngPosOf(id)) ngSel.delete(id);
  document.querySelectorAll('#ngInner .node[data-id]').forEach(el=>el.classList.toggle('selected', ngSel.has(el.dataset.id)));
  const info=$('ngSelInfo'); if(info) info.textContent = ngSel.size>1 ? `${ngSel.size} nodi selezionati` : '';
}
function setSelection(ids){ ngSel=new Set(ids); applySelection(); }
// Mentre si trascina vicino al bordo del canvas (o oltre), la vista scorre da sola; onScroll riposiziona ciò che si sta trascinando.
function ngAutoScroll(getPointer, onScroll){
  let raf=0, stopped=false;
  const EDGE=48, MAX=18;
  const speed=d=>d<EDGE ? Math.ceil((EDGE-Math.max(d,0))/EDGE*MAX) : 0;
  const step=()=>{
    if(stopped) return;
    const p=getPointer(), r=$('ngWrap').getBoundingClientRect();
    const vx=speed(p.x-r.left)-speed(r.right-p.x), vy=speed(p.y-r.top)-speed(r.bottom-p.y);
    if(vx||vy){
      const ox=ngTx, oy=ngTy;
      ngTx+=vx; ngTy+=vy; clampPan();
      if(ngTx!==ox||ngTy!==oy){ applyNgTransform(); onScroll(); }
    }
    raf=requestAnimationFrame(step);
  };
  raf=requestAnimationFrame(step);
  return ()=>{ stopped=true; cancelAnimationFrame(raf); };
}
function dragNode(hd,pos,el){
  const id=el.dataset.id;
  hd.onpointerdown=e=>{
    if(e.target.tagName==='BUTTON'||e.target.tagName==='INPUT')return;
    if(e.pointerType==='mouse' && e.button!==0)return;
    e.stopPropagation();
    // Maiusc / Ctrl + clic: aggiunge o toglie il nodo dalla selezione
    if(e.shiftKey||e.ctrlKey||e.metaKey){
      if(ngSel.has(id)) ngSel.delete(id); else ngSel.add(id);
      applySelection(); return;
    }
    const wasSelected=ngSel.has(id);
    if(!wasSelected) setSelection([id]);
    const group=[...ngSel].map(i=>({pos:ngPosOf(i), el:ngNodeEl(i)})).filter(g=>g.pos&&g.el);
    group.forEach(g=>{ g.x=g.pos.x; g.y=g.pos.y; bringToFront(g.el); });
    bringToFront(el);
    // limiti comuni: il gruppo si ferma tutto insieme al bordo della tela, senza deformarsi
    const dxMin=Math.max(...group.map(g=>-NG_OX-g.x)), dxMax=Math.min(...group.map(g=>NG_CW-230-g.x));
    const dyMin=Math.max(...group.map(g=>-NG_OY-g.y)), dyMax=Math.min(...group.map(g=>NG_CH-200-g.y));
    const start=ngWorldAt(e.clientX,e.clientY);
    let ptr={x:e.clientX,y:e.clientY}, moved=false, stopScroll=null;
    const apply=()=>{
      const w=ngWorldAt(ptr.x,ptr.y);
      const dx=Math.max(dxMin,Math.min(dxMax,Math.round(w.x-start.x)));
      const dy=Math.max(dyMin,Math.min(dyMax,Math.round(w.y-start.y)));
      for(const g of group){
        g.pos.x=g.x+dx; g.pos.y=g.y+dy;
        g.el.style.left=(g.pos.x+NG_OX)+'px'; g.el.style.top=(g.pos.y+NG_OY)+'px';
      }
      drawWires();
    };
    const move=ev=>{
      ptr={x:ev.clientX,y:ev.clientY};
      if(!moved){
        if(Math.abs(ev.clientX-e.clientX)+Math.abs(ev.clientY-e.clientY)<3) return;
        moved=true; stopScroll=ngAutoScroll(()=>ptr, apply);
      }
      apply();
    };
    const up=()=>{
      document.removeEventListener('pointermove',move);
      document.removeEventListener('pointerup',up);
      document.removeEventListener('pointercancel',up);
      if(stopScroll) stopScroll();
      if(moved) ngDirtyOnly();
      else if(wasSelected && ngSel.size>1) setSelection([id]);   // clic semplice su un nodo del gruppo: resta solo lui
    };
    document.addEventListener('pointermove',move);
    document.addEventListener('pointerup',up);
    document.addEventListener('pointercancel',up);
  };
}
// Maiusc/Ctrl + trascinamento sullo sfondo: rettangolo di selezione (si aggiunge alla selezione esistente).
function startMarquee(e){
  e.preventDefault();
  const wrap=$('ngWrap'), base=new Set(ngSel);
  const box=document.createElement('div'); box.className='ng-marquee'; wrap.appendChild(box);
  const a=ngWorldAt(e.clientX,e.clientY);
  let ptr={x:e.clientX,y:e.clientY};
  const update=()=>{
    const b=ngWorldAt(ptr.x,ptr.y);
    const x1=Math.min(a.x,b.x), x2=Math.max(a.x,b.x), y1=Math.min(a.y,b.y), y2=Math.max(a.y,b.y);
    box.style.left=(x1*ngScale+ngTx)+'px'; box.style.top=(y1*ngScale+ngTy)+'px';
    box.style.width=((x2-x1)*ngScale)+'px'; box.style.height=((y2-y1)*ngScale)+'px';
    const sel=new Set(base);
    document.querySelectorAll('#ngInner .node[data-id]').forEach(el=>{
      const nx=el.offsetLeft-NG_OX, ny=el.offsetTop-NG_OY;
      if(nx<x2 && nx+el.offsetWidth>x1 && ny<y2 && ny+el.offsetHeight>y1) sel.add(el.dataset.id);
    });
    setSelection(sel);
  };
  const stopScroll=ngAutoScroll(()=>ptr, update);
  const move=ev=>{ ptr={x:ev.clientX,y:ev.clientY}; update(); };
  const up=()=>{
    document.removeEventListener('pointermove',move);
    document.removeEventListener('pointerup',up);
    document.removeEventListener('pointercancel',up);
    stopScroll(); box.remove();
  };
  document.addEventListener('pointermove',move);
  document.addEventListener('pointerup',up);
  document.addEventListener('pointercancel',up);
}
function deleteSelected(){
  const ids=[...ngSel].filter(i=>i!=='out');
  if(!ids.length) return;
  if(ids.length>1 && !confirm(t('Eliminare {n} nodi selezionati?',{n:ids.length}))) return;
  const del=new Set(ids);
  ng.graph.nodes=ng.graph.nodes.filter(n=>!del.has(n.id));
  ng.graph.links=ng.graph.links.filter(l=>!del.has(l.from)&&!del.has(l.to));
  ngSel.clear();
  relinked();
}
// Duplica i nodi selezionati mantenendo i collegamenti fra loro; gli ingressi da nodi esterni al gruppo restano collegati.
function duplicateSelected(){
  const ids=[...ngSel].filter(i=>i!=='out');
  if(!ids.length) return;
  const map={};
  for(const id of ids){
    const n=ng.graph.nodes.find(x=>x.id===id); if(!n) continue;
    const newId=nextNodeId();
    const clone={id:newId,type:n.type,x:Math.min(NG_CW-230,n.x+30),y:Math.min(NG_CH-200,n.y+30),params:JSON.parse(JSON.stringify(n.params))};
    if(n.name) clone.name=n.name;
    if(n.collapsed) clone.collapsed=true;
    ng.graph.nodes.push(clone); map[id]=newId;
  }
  for(const l of [...ng.graph.links]){
    if(!map[l.to]) continue;
    ng.graph.links.push({...l, from:map[l.from]||l.from, to:map[l.to]});
  }
  ngSel=new Set(Object.values(map));
  relinked();
}
function drawPath(p,a,b){const dx=Math.max(40,Math.abs(b.x-a.x)/2);p.setAttribute('d',`M${a.x},${a.y} C${a.x+dx},${a.y} ${b.x-dx},${b.y} ${b.x},${b.y}`)}
function drawWires(){
  const svg=$('ngWires');svg.replaceChildren();
  ng.graph.links.forEach(l=>{
    const fromEl=document.querySelector(`#ngInner .node[data-id="${l.from}"]`);
    if(!fromEl)return;
    const sourcePort=l.from_port?fromEl.querySelector(`.algo-value-out[data-port="${l.from_port}"]`):null;
    const from={x:fromEl.offsetLeft+fromEl.offsetWidth-2,y:fromEl.offsetTop+(sourcePort?sourcePort.offsetTop+sourcePort.offsetHeight/2:16)};
    if(l.to==='out'){
      const out=document.querySelector('#ngInner .node.out');
      if(!out)return;
      const to={x:out.offsetLeft+2,y:out.offsetTop+16};
      const p=document.createElementNS(SVGNS,'path');
      drawPath(p,from,to);svg.appendChild(p);
      return;
    }
    const toNode=document.querySelector(`#ngInner .node[data-id="${l.to}"]`);
    if(!toNode)return;
    const portEl=toNode.querySelector(`.port.i.dyn[data-port="${l.to_port}"]`);
    if(!portEl)return;
    const to={
      x:toNode.offsetLeft + portEl.offsetLeft + portEl.offsetWidth/2,
      y:toNode.offsetTop  + portEl.offsetTop  + portEl.offsetHeight/2,
    };
    const p=document.createElementNS(SVGNS,'path');
    if(['in','a','b','m','si','no'].includes(l.to_port)){
      p.setAttribute('stroke','#ffa500'); p.setAttribute('stroke-width','2');
    }else{
      p.setAttribute('stroke','#2f8bff'); p.setAttribute('stroke-dasharray','4 3');
    }
    drawPath(p,from,to);svg.appendChild(p);
  });
}
// L'uscita i del nodo Per non conta: per costruzione pilota i nodi che stanno nel suo stesso ingresso.
const isForILink=l=>l.from_port==='i'&&ng.graph.nodes.find(x=>x.id===l.from)?.type==='for';
function linkMakesCycle(fromId,toId,fromPort=null){
  if(fromId===toId) return true;
  if(fromPort==='i'&&ng.graph.nodes.find(x=>x.id===fromId)?.type==='for') return false;
  const seen=new Set(), st=[toId];
  while(st.length){
    const c=st.pop(); if(c===fromId) return true;
    if(seen.has(c)) continue; seen.add(c);
    ng.graph.links.forEach(l=>{ if(l.from===c && l.to!=='out' && !isForILink(l)) st.push(l.to); });
  }
  return false;
}
let ngLastPortDown={key:'',t:0};
function startLink(e,fromId,fromPort=null){
  e.preventDefault();e.stopPropagation();
  if(e.button!==0)return;
  // Secondo clic di un doppio clic sulla stessa porta: serve solo a scollegare, non avvia un collegamento
  const key=fromId+'|'+(fromPort||''),now=performance.now(),second=ngLastPortDown.key===key&&now-ngLastPortDown.t<500;
  ngLastPortDown={key,t:now};if(second)return;
  const sx=e.clientX,sy=e.clientY;
  const fromEl=document.querySelector(`#ngInner .node[data-id="${fromId}"]`);
  bringToFront(fromEl);
  const inner=$('ngInner');
  const sourcePort=fromPort?fromEl.querySelector(`.algo-value-out[data-port="${fromPort}"]`):null;
  const a={x:fromEl.offsetLeft+fromEl.offsetWidth-2,y:fromEl.offsetTop+(sourcePort?sourcePort.offsetTop+sourcePort.offsetHeight/2:16)};
  const tmp=document.createElementNS(SVGNS,'path');tmp.setAttribute('class','tmp');
  $('ngWires').appendChild(tmp);
  const move=ev=>{
    const r=inner.getBoundingClientRect();
    drawPath(tmp,a,{x:(ev.clientX-r.left)/ngScale,y:(ev.clientY-r.top)/ngScale});
  };
  const up=ev=>{
    document.removeEventListener('pointermove',move);
    document.removeEventListener('pointerup',up);
    tmp.remove();
    if(Math.hypot(ev.clientX-sx,ev.clientY-sy)<6)return;   // clic senza trascinare: nessun collegamento
    const hit=document.elementFromPoint(ev.clientX,ev.clientY);
    if(!hit||!hit.closest)return;
    const src=ng.graph.nodes.find(x=>x.id===fromId);
    if(!src)return;
    const portEl=hit.closest('.port.i.dyn');
    if(portEl){
      const toId=portEl.dataset.for,port=portEl.dataset.port;
      if(linkMakesCycle(fromId,toId,fromPort)){ ngStatus(fromId===toId&&src.type==='for'?'La i del nodo Per non può pilotare i suoi Da, A e Passo.':'Collegamento non valido: creerebbe un anello.'); return; }
      if(['in','a','b','m','si','no'].includes(port)){
        const dst=ng.graph.nodes.find(x=>x.id===toId);
        if(fromPort||(!NG_DRAW_TYPES.includes(src.type) && !NG_MOD_TYPES.includes(src.type))){
          ngStatus('Questa porta accetta solo nodi di disegno o modificatori.'); return;
        }
        ng.graph.links=ng.graph.links.filter(l=>!(l.to===toId&&l.to_port===port));
        ng.graph.links.push({from:fromId,to:toId,to_port:port,...(fromPort?{from_port:fromPort}:{})}); relinked();
      }else{
        if(!NG_VALUE_TYPES.includes(src.type)){
          ngStatus('Solo un nodo numerico può essere collegato a una porta blu.'); return;
        }
        if(src.type==='algo'&&!fromPort){ngStatus('Per collegare un valore usa la porta viola numerata 1 o 2.');return}
        if(src.type==='if'&&!fromPort){ngStatus('Per collegare un valore usa la porta verde chiaro del nodo Se (riga «uscita numerica»).');return}
        if(src.type==='fmt'){
          const dst=ng.graph.nodes.find(x=>x.id===toId);
          if(!dst||!((dst.type==='text'&&port==='text')||(dst.type==='fmt'&&['va','vb','vc'].includes(port)))){
            ngStatus('Il Formato produce testo: collegalo al Testo di un nodo Testo o ad A, B, C di un altro Formato.');return;
          }
        }
        if(src.type==='for'&&!fromPort){ngStatus('Per collegare la i usa la porta verde chiaro del nodo Per (riga «i = giro in corso»).');return}
        ng.graph.links=ng.graph.links.filter(l=>!(l.to===toId&&l.to_port===port));
        ng.graph.links.push({from:fromId,to:toId,to_port:port,...(fromPort?{from_port:fromPort}:{})}); relinked();
      }
      return;
    }
    const outEl=hit.closest('.node.out');
    if(outEl){
      if(fromPort||(NG_VALUE_TYPES.includes(src.type) && !NG_DRAW_TYPES.includes(src.type) && !NG_MOD_TYPES.includes(src.type))){
        ngStatus('Il nodo '+src.type+' non si collega all\'Uscita.'); return;
      }
      if(!ng.graph.links.some(l=>l.from===fromId&&l.to==='out')){
        ng.graph.links.push({from:fromId,to:'out'}); relinked();
      }
    }
  };
  document.addEventListener('pointermove',move);
  document.addEventListener('pointerup',up);
}
function removeBind(toId,port){
  const before=ng.graph.links.length;
  ng.graph.links=ng.graph.links.filter(l=>!(l.to===toId&&l.to_port===port));
  if(ng.graph.links.length!==before) relinked();
}
function relinked(){renderNodes();ngChanged()}
// Doppio clic su un'uscita: toglie tutti i collegamenti che partono da quella porta (non ne crea mai)
function unlinkOutput(id,fromPort=null){
  const before=ng.graph.links.length;
  ng.graph.links=ng.graph.links.filter(l=>!(l.from===id&&(l.from_port||null)===(fromPort||null)));
  if(ng.graph.links.length!==before) relinked();
}
function moveLayer(link,d){
  const L=ng.graph.links,i=L.indexOf(link),outs=L.map((l,k)=>l.to==='out'?k:-1).filter(k=>k>=0);
  const pos=outs.indexOf(i),j=pos+d;if(j<0||j>=outs.length)return;
  [L[outs[pos]],L[outs[j]]]=[L[outs[j]],L[outs[pos]]];relinked();
}
function removeNode(id){
  ng.graph.nodes=ng.graph.nodes.filter(n=>n.id!==id);
  ng.graph.links=ng.graph.links.filter(l=>l.from!==id&&l.to!==id);
  relinked();
}
function duplicateNode(id){
  const n=ng.graph.nodes.find(x=>x.id===id); if(!n)return;
  const newId=nextNodeId();
  const clone={id:newId,type:n.type,x:n.x+20,y:n.y+20,params:JSON.parse(JSON.stringify(n.params))};
  if(n.name) clone.name=n.name;
  if(n.collapsed) clone.collapsed=true;
  ng.graph.nodes.push(clone);
  ng.graph.links.filter(l=>l.to===id).forEach(l=>{
    ng.graph.links.push({from:l.from,to:newId,to_port:l.to_port});
  });
  relinked();
  const el=document.querySelector(`#ngInner .node[data-id="${newId}"]`);
  if(el) bringToFront(el);
}
function addNode(type, x=null, y=null){
  if(!ng.graph || !NG_TYPES[type])return;
  if(['tr_from','tr_to','progress','mix'].includes(type)){
    applyKindUI();
    const group=document.querySelector('#ngPalette .ng-palette-tr');
    if(group)group.open=true;
  }
  const i=ng.graph.nodes.length;
  const id=nextNodeId();
  const n={id,type,x:x===null?30+(i%3)*240:x,y:y===null?30+Math.floor(i/3)*250:y,params:{...NG_TYPES[type].def}};
  ng.graph.nodes.push(n);

  // Nelle transizioni, ripristina automaticamente i collegamenti strutturali
  // quando si reinserisce una sorgente o il nodo Mix dopo averli cancellati.
  if(ng.graph.kind==='transition'){
    const firstMix=()=>ng.graph.nodes.find(x=>x.type==='mix');
    if(type==='tr_from'||type==='tr_to'){
      const mix=firstMix(),port=type==='tr_from'?'a':'b';
      if(mix&&!ng.graph.links.some(l=>l.to===mix.id&&l.to_port===port))
        ng.graph.links.push({from:id,to:mix.id,to_port:port});
    }else if(type==='mix'){
      for(const [source,port] of [['tr_from','a'],['tr_to','b']]){
        const src=ng.graph.nodes.find(x=>x.type===source);
        if(src&&!ng.graph.links.some(l=>l.to===id&&l.to_port===port))
          ng.graph.links.push({from:src.id,to:id,to_port:port});
      }
      if(!ng.graph.links.some(l=>l.from===id&&l.to==='out'))
        ng.graph.links.push({from:id,to:'out'});
    }
  }
  relinked();
  const el=document.querySelector(`#ngInner .node[data-id="${id}"]`);
  if(el) bringToFront(el);
}
async function selectGraph(){
  const v=$('ngSelect').value;
  if(ng.dirty&&!confirm('Hai modifiche non salvate: verranno perse. Continuare?')){fillGraphSelect();return}
  if(!v){setGraph(null,'Nuovo grafo',defaultGraph());fitView();return}
  try{const g=await api('/api/graphs/'+v);setGraph(g.id,g.name,g.graph);fitView()}
  catch(e){ngStatus('Errore: '+e.message)}
}
async function saveGraph(asNew=false){
  const name=$('ngName').value.trim()||'Senza nome';
  try{
    const id=asNew?null:ng.id;
    const g=await api(id?'/api/graphs/'+id:'/api/graphs',{method:id?'PUT':'POST',headers:JSONH,body:JSON.stringify({name,graph:graphWithSize()})});
    ng.id=g.id;ng.name=g.name;ng.dirty=false;$('ngDirty').textContent='';
    await loadGraphs();ngStatus('Grafo salvato.');
  }catch(e){ngStatus('Errore salvataggio: '+e.message)}
}
/* ── Import / esportazione JSON ─────────────────────────────────────────────
   File singolo: {format:'pixelanim-graph', version, name, graph}  (accettato anche il solo grafo {nodes, links, out})
   Backup:       {format:'pixelanim-graphs', version, graphs:[{name, graph}, …]} */
const GRAPH_FILE_VERSION=1;
function downloadJSON(filename,obj){
  const blob=new Blob([JSON.stringify(obj,null,2)],{type:'application/json'});
  const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=filename;
  document.body.appendChild(a);a.click();a.remove();
  setTimeout(()=>URL.revokeObjectURL(a.href),1000);
}
function safeFileName(s){
  return String(s||'').normalize('NFKD').replace(/[^\w\- ]+/g,'').trim().replace(/\s+/g,'-').slice(0,60)||'grafo';
}
function exportGraph(){
  if(!ng.graph) return;
  if(!confirmCustomFontsExport(graphCustomFonts(ng.graph)))return;
  const name=$('ngName').value.trim()||'Senza nome';
  downloadJSON(`${safeFileName(name)}.pixelanim-graph.json`,
    {format:'pixelanim-graph',version:GRAPH_FILE_VERSION,name,exported_at:new Date().toISOString(),graph:graphWithSize()});
  ngStatus('Grafo esportato.');
}
async function exportGraphGif(){
  if(!ng.graph) return;
  const btn=$('ngExportGif'); if(btn.disabled) return;
  const [w,h]=$('ngSize').value.split('x').map(Number);
  const fps=Math.min(30,Math.max(1,Number($('ngFps').value)||8));
  const maxScale=Math.max(1,Math.min(64,Math.floor(2048/Math.max(w,h))));
  const scale=Math.max(1,Math.min(maxScale,Math.round(Number($('ngGifScale').value)||16)));
  $('ngGifScale').value=scale;
  const body={graph:ng.graph,width:w,height:h,fps,scale,grid:$('ngGifGrid').checked};
  if(trMode()) Object.assign(body,{duration:Number(ng.graph.duration)||1.5,from_src:trSrcBody(ngTrSrc.from),to_src:trSrcBody(ngTrSrc.to)});
  const old=btn.textContent; btn.disabled=true; btn.textContent='Esporto…'; ngStatus('Esportazione GIF in corso…');
  try{
    const res=await fetch('/api/graphs/export-gif',{method:'POST',headers:JSONH,body:JSON.stringify(body)});
    if(!res.ok){const d=await res.json().catch(()=>({}));throw new Error(typeof d.detail==='string'?d.detail:'Esportazione GIF non riuscita')}
    const n=res.headers.get('X-Frame-Count');
    const url=URL.createObjectURL(await res.blob());
    const a=document.createElement('a');a.href=url;a.download=`${safeFileName($('ngName').value.trim()||'grafo')}.gif`;
    document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),2000);
    ngStatus(`GIF esportata · ${n||'?'} frame · ${w*scale}×${h*scale} px`);
  }catch(e){ngStatus('Errore esportazione GIF: '+(e.message||e))}
  finally{btn.disabled=false;btn.textContent=old}
}
async function exportAllGraphs(){
  try{
    const d=await api('/api/graphs/export');
    if(!d.graphs.length){ngStatus('Nessun grafo salvato da esportare.');return}
    await loadFonts();
    if(!confirmCustomFontsExport([...new Set(d.graphs.flatMap(g=>graphCustomFonts(g.graph)))],true))return;
    downloadJSON(`pixelanim-grafi-${new Date().toISOString().slice(0,10)}.json`,d);
    ngStatus(`Esportati ${d.graphs.length} grafi.`);
  }catch(e){ngStatus('Errore esportazione: '+e.message)}
}
function readFileText(file){
  return new Promise((res,rej)=>{const r=new FileReader();r.onload=()=>res(String(r.result));r.onerror=()=>rej(r.error);r.readAsText(file)});
}
async function importBundle(data){
  const items=data.graphs.filter(g=>g&&typeof g==='object'&&g.graph&&typeof g.graph==='object')
    .map(g=>({name:String(g.name||'Senza nome').slice(0,200),graph:g.graph,archived:g.archived===true}));
  if(!items.length){ngStatus('Il file non contiene grafi.');return}
  if(!confirm(`Importare ${items.length} grafi nel database? Quelli con un nome già esistente verranno rinominati.`)) return;
  await loadFonts();
  const lostFonts=[...new Set(items.flatMap(it=>remapImportedFonts(it.graph)))];
  try{
    const r=await api('/api/graphs/import',{method:'POST',headers:JSONH,body:JSON.stringify({graphs:items})});
    await loadGraphs();
    const bad=r.results.filter(x=>!x.ok);
    const warn=r.results.filter(x=>x.ok&&x.warnings&&x.warnings.length);
    ngStatus(`Importati ${r.imported} grafi`+(bad.length?`; scartati ${bad.length}: `+bad.map(b=>`${b.name} (${b.error})`).join('; '):'.')
      +(warn.length?' Attenzione: '+warn.map(x=>`${x.name}: ${x.warnings.join(', ')}`).join('; ')+'.':'')
      +(lostFonts.length?` Font non trovati, sostituiti con il 5×7: ${lostFonts.join(', ')}.`:''));
  }catch(e){ngStatus('Importazione non riuscita: '+e.message)}
}
async function importFile(file){
  if(!file) return;
  if(file.size>5_000_000){ngStatus('File troppo grande.');return}
  let data;
  try{data=JSON.parse(await readFileText(file))}catch{ngStatus('File non valido: non è un JSON.');return}
  await importGraphData(data,file.name.replace(/\.pixelanim-graph\.json$|\.json$/i,''));
}
// Importa un grafo singolo o un backup già letto (da file o dagli appunti)
async function importGraphData(data,base){
  if(!data||typeof data!=='object'||Array.isArray(data)){ngStatus('File non riconosciuto: non contiene un grafo.');return}
  if(Number(data.version)>GRAPH_FILE_VERSION){ngStatus('File creato con una versione più recente: aggiorna Broadcast per importarlo.');return}
  if(Array.isArray(data.graphs)){
    if(data.format&&data.format!=='pixelanim-graphs'){ngStatus('Formato file non riconosciuto.');return}
    await importBundle(data);return;
  }
  let graph,name;
  if(data.graph&&typeof data.graph==='object'){
    if(data.format&&data.format!=='pixelanim-graph'){ngStatus('Formato file non riconosciuto.');return}
    graph=data.graph;name=data.name;
  }else if(Array.isArray(data.nodes)){graph=data;name=base}
  else{ngStatus('File non riconosciuto: non contiene un grafo.');return}
  if(ng.dirty&&!confirm('Hai modifiche non salvate: verranno perse. Continuare?')) return;
  await loadFonts();
  const lostFonts=remapImportedFonts(graph);
  try{
    const r=await api('/api/graphs/validate',{method:'POST',headers:JSONH,body:JSON.stringify({graph})});
    setGraph(null,String(name||base||'Grafo importato').trim().slice(0,60)||'Grafo importato',r.graph);
    fitView();ngDirtyOnly();
    ngStatus('Grafo importato: controllalo e premi Salva per tenerlo.'+(r.warnings&&r.warnings.length?' Attenzione: '+r.warnings.join('; ')+'.':'')
      +(lostFonts.length?` Font non trovati, sostituiti con il 5×7: ${lostFonts.join(', ')}.`:''));
  }catch(e){ngStatus('Importazione non riuscita: '+e.message)}
}
async function deleteGraph(){
  if(!ng.id){setGraph(null,'Nuovo grafo',defaultGraph());fitView();return}
  if(!confirm(`Eliminare il grafo "${ng.name}"?`))return;
  try{
    await api('/api/graphs/'+ng.id,{method:'DELETE'});
    await loadGraphs();
    if(graphs.length){const g=await api('/api/graphs/'+graphs[0].id);setGraph(g.id,g.name,g.graph)}
    else setGraph(null,'Nuovo grafo',defaultGraph());
    fitView();ngStatus('Grafo eliminato.');
  }catch(e){ngStatus('Errore: '+e.message)}
}
function graphHasSeconds(){
  if(!ng.graph||!ng.graph.nodes)return false;
  const findNodes=(nid)=>{
    const n=ng.graph.nodes.find(x=>x.id===nid); if(!n)return [];
    let res=[n];
    const ins=ng.graph.links.filter(l=>l.to===nid && ['in','a','b'].includes(l.to_port));
    for(const i of ins) res=res.concat(findNodes(i.from));
    return res;
  };
  const outs=(ng.graph.links||[]).filter(l=>l.to==='out').map(l=>l.from);
  for(const nid of outs){
    const tree=findNodes(nid);
    for(const n of tree){
      if(n.type==='clock'&&['SS','HH:MM:SS'].includes((n.params||{}).part))return true;
    }
  }
  return false;
}

/* ── Palette del grafo ─────────────────────────────────────────────────────
   Automatica: il server sceglie i 15 colori migliori (+ nero) tra quelli usati dagli elementi.
   Bloccata: palette fissa del grafo (modificabile a mano); i colori degli elementi si
   agganciano alla casella più vicina. */
function usedPaletteIdx(){
  const s=new Set();
  for(const f of ngFrames){for(const ch of f){if(ch!=='0')s.add(parseInt(ch,16))}}
  return s;
}
function renderGraphPalette(){
  const grid=$('ngPalGrid'),lock=$('ngPalLock'),info=$('ngPalInfo');
  if(!grid||!lock||!ng.graph)return;
  const locked=graphPaletteLocked();
  lock.checked=locked;
  const pal=locked?ng.graph.palette:ngPal;
  const used=usedPaletteIdx();
  const mode=locked?'locked':'auto';
  if(grid.dataset.mode!==mode||grid.children.length!==15){
    grid.replaceChildren();grid.dataset.mode=mode;
    for(let i=1;i<16;i++){
      let el;
      if(locked){
        el=document.createElement('input');el.type='color';
        el.oninput=()=>{ng.graph.palette[i]=el.value.toLowerCase();ngChanged()};
      }else{el=document.createElement('span')}
      grid.appendChild(el);
    }
  }
  [...grid.children].forEach((el,j)=>{
    const i=j+1,c=(pal&&pal[i])||'#000000';
    if(locked){if(document.activeElement!==el)el.value=c}else el.style.background=c;
    el.title=`${i} · ${c}`;
    el.classList.toggle('unused',!used.has(i));
  });
  info.textContent=locked
    ?`Palette bloccata · ${used.size} caselle su 15 in uso. Gli elementi si agganciano al colore più vicino.`
    :(ngFrames.length?`Automatica · ${used.size} colori scelti tra quelli degli elementi.`:'Automatica');
}
if($('ngPalLock'))$('ngPalLock').onchange=e=>{
  if(!ng.graph)return;
  if(e.target.checked){
    const base=(Array.isArray(ngPal)&&ngPal.length===16)?ngPal:palette;
    ng.graph.palette_mode='manual';
    ng.graph.palette=base.map((c,i)=>i===0?'#000000':String(c).toLowerCase());
  }else{delete ng.graph.palette_mode;delete ng.graph.palette}
  renderNodes();renderGraphPalette();ngChanged();
};
/* ── Timeline e keyframe ────────────────────────────────────────────────────
   Ogni ingresso collegabile può avere i suoi keyframe: params.kf = {porta: [{t, v, e}]}; nel nodo Valore, che ha
   un solo campo, params.kf è direttamente la lista. Se la porta è collegata a un nodo vince il collegamento.
   e = curva del tratto fino al keyframe successivo (in, out, inout; assente = lineare).
   t è in SECONDI: il movimento dura uguale anche se il palinsesto usa FPS diversi. Nella timeline si ragiona in frame, agli FPS dell'anteprima
   (ngFpsCur). La durata scelta con «Frame totali» è graph.length, anch'essa in secondi. */
const NG_TL_KEY='pixelanim.ngTimelineCollapsed', KF_MAX=200;
let tlDrag=null;                       // keyframe che si sta trascinando
function kfOf(n,port='v'){const kf=n.params?.kf,l=n.type==='value'?kf:kf?.[port];return Array.isArray(l)?l:[]}
// Porte del nodo animate dai keyframe (quelle collegate a un altro nodo seguono il collegamento).
function kfPorts(n){
  const ports=n.type==='value'?['v']:(NG_TYPES[n.type]?.bind||[]);
  return ports.filter(p=>kfOf(n,p).length&&!ng.graph?.links.some(l=>l.to===n.id&&l.to_port===p));
}
function kfPortLabel(n,port){const t=NG_TYPES[n.type];return [...(t.txt||[]),...(t.num||[])].find(x=>x[0]===port)?.[1]||port}
// Valore come si vede nel campo: gli ingressi interi vengono arrotondati, come fa il render.
function kfShown(n,port,v){return typeof v==='string'?v:String(isFloatPort(n.type,port)?kfRound(v):bindShown(v,false))}
function kfSec(k,fps){return Math.round(k/fps*1e6)/1e6}
function kfFrame(key,fps){return Math.round(key.t*fps)}
const KF_CURVES=[['linear','Lineare'],['in','Accelera'],['out','Rallenta'],['inout','Dolce']];
function kfCurve(u,e){return e==='in'?u*u:e==='out'?1-(1-u)*(1-u):e==='inout'?u*u*(3-2*u):u}   // come _tr_curve nel backend
function kfEval(kf,t){                 // come _eval_keyframes nel backend
  if(t<=kf[0].t)return kf[0].v;
  for(let i=1;i<kf.length;i++){
    const a=kf[i-1],b=kf[i];
    if(Math.abs(t-b.t)<1e-4)return b.v;
    if(t<b.t)return typeof a.v==='string'?a.v:a.v+(b.v-a.v)*kfCurve((t-a.t)/(b.t-a.t),a.e);
  }
  return kf[kf.length-1].v;
}
// Liste nuove a ogni modifica: gli altri keyframe restano intatti, quello sul frame k viene sostituito
// (se non se ne indica un'altra, conserva la sua curva).
function kfWithout(kf,k,fps){return kf.filter(x=>kfFrame(x,fps)!==k)}
function kfWith(kf,k,v,fps,e=kf.find(x=>kfFrame(x,fps)===k)?.e){
  return [...kfWithout(kf,k,fps),kfKey(kfSec(k,fps),v,e)].sort((a,b)=>a.t-b.t);
}
function kfKey(t,v,e){return e&&e!=='linear'?{t,v,e}:{t,v}}
function kfEase(kf,from,e){return kf.map(x=>from===null||x.t===from?kfKey(x.t,x.v,e):x)}   // from null = tutti i tratti
function kfMove(kf,from,to,fps){const x=kf.find(y=>kfFrame(y,fps)===from);return x&&from!==to?kfWith(kfWithout(kf,from,fps),to,x.v,fps,x.e||'linear'):kf}
const kfRound=v=>typeof v==='string'?v:Math.round(v*1000)/1000;

const tlCount=()=>Math.max(1,ngFrames.length);
const tlK=()=>Math.max(0,Math.min(tlCount()-1,ngK));
const tlPct=k=>((k+.5)/tlCount()*100)+'%';
const tlNode=id=>ng.graph?.nodes.find(x=>x.id===id);
function tlPlay(on){
  if(on&&ngPaused)ngTimeOrigin=performance.now()-tlK()/ngFpsCur*1000;
  ngPaused=!on;ngK=tlK();drawFrame();
}
function tlSeek(k){
  if(document.activeElement?.dataset?.kf)document.activeElement.blur();   // conferma il valore sul frame di partenza
  ngPaused=true;ngK=Math.max(0,Math.min(tlCount()-1,Math.round(k)));drawFrame();if(trMode())$('ngTrScrub').value=String(ngK);
}
function kfSave(n,port,kf){
  if(kf.length>KF_MAX){ngStatus('Troppi keyframe in questo ingresso.');return}
  if(n.type==='value'){if(kf.length)n.params.kf=kf;else delete n.params.kf}
  else{
    const all={...n.params.kf};
    if(kf.length)all[port]=kf;else delete all[port];
    if(Object.keys(all).length)n.params.kf=all;else delete n.params.kf;
  }
  ngChanged();refreshNodeLabels();tlRender();
}
function kfToggle(n,port){
  tlPlay(false);
  const kf=kfOf(n,port),k=tlK(),fixed=n.params[port];
  const cur=kf.length?kfRound(kfEval(kf,k/ngFpsCur)):port==='text'?String(fixed??''):(Number(fixed)||0);
  if(kf.some(x=>kfFrame(x,ngFpsCur)===k)){
    const rest=kfWithout(kf,k,ngFpsCur);
    if(!rest.length)n.params[port]=port==='text'?cur:Number(kfShown(n,port,cur));    // tolto l'ultimo, l'ingresso torna a un valore fisso
    kfSave(n,port,rest);
  }else kfSave(n,port,kfWith(kf,k,cur,ngFpsCur));
}
// Campo di un ingresso collegabile (o del nodo Valore): ◆ aggiunge o toglie il keyframe sul frame del cursore.
// Se l'ingresso ha già keyframe, scrivere un valore lo assegna al frame del cursore.
function kfField(n,port,inp,field){
  inp.dataset.kf=n.id;
  inp.addEventListener('focus',()=>{if(kfOf(n,port).length&&!ngPaused)tlPlay(false)});
  const isText=inp.type==='text',ev=isText?'oninput':'onchange',plain=inp[ev];
  inp[ev]=()=>{
    if(!kfOf(n,port).length){plain();return}
    let v=inp.value;                   // letto prima della pausa, che riscrive il campo (rotella del mouse senza focus)
    if(!isText){
      v=(isFloatPort(n.type,port)?parseFloat(v):parseInt(v,10))||0;
      v=Math.max(Number(inp.min),Math.min(Number(inp.max),v));
    }
    if(!ngPaused)tlPlay(false);
    if(!isText)inp.value=v;
    kfSave(n,port,kfWith(kfOf(n,port),tlK(),v,ngFpsCur));
  };
  const lbl=field.querySelector('label');
  lbl.style.cssText='display:flex;align-items:center;justify-content:space-between';
  const b=document.createElement('button');b.type='button';b.className='kf-btn';b.dataset.kfBtn=n.id;b.dataset.kfPort=port;b.textContent='◆';
  b.title='Aggiungi o togli un keyframe sul frame del cursore';
  b.onclick=ev=>{ev.preventDefault();ev.stopPropagation();kfToggle(n,port)};
  lbl.appendChild(b);
}
function tlUpdate(){                   // a ogni frame: cursore, contatore e campi con keyframe
  if(!ng.graph)return;
  const k=tlK(),n=tlCount(),r=$('ngTlRuler');
  $('ngTlHead').style.left=tlPct(k);
  $('ngTlPos').textContent=`Frame ${k+1} / ${n} · ${(k/ngFpsCur).toFixed(2)} s`;
  r.setAttribute('aria-valuemax',n);r.setAttribute('aria-valuenow',k+1);
  const ic=ngPaused?'▶':'⏸';if($('ngTlPlay').textContent!==ic)$('ngTlPlay').textContent=ic;
  document.querySelectorAll('#ngInner input[data-kf]').forEach(i=>{
    const nd=tlNode(i.dataset.kf);const kf=nd?kfOf(nd,i.dataset.port):[];if(!kf.length||i===document.activeElement)return;   // non toccare ciò che si sta scrivendo
    const v=kfShown(nd,i.dataset.port,kfEval(kf,k/ngFpsCur));if(i.value!==v)i.value=v;
  });
  document.querySelectorAll('#ngInner [data-kf-btn]').forEach(b=>{
    const nd=tlNode(b.dataset.kfBtn),kf=nd?kfOf(nd,b.dataset.kfPort):[];
    b.classList.toggle('has',kf.length>0);
    b.classList.toggle('on',kf.some(x=>kfFrame(x,ngFpsCur)===k));
  });
}
function tlRender(){                   // righello, righe dei nodi e keyframe
  if(!ng.graph||tlDrag)return;
  const total=tlCount(),ruler=$('ngTlRuler'),rows=$('ngTlRows');
  const step=[1,2,5,10,20,25,50,100,200,500].find(s=>total/s<=20)||1000;
  ruler.replaceChildren();
  for(let f=1;f<=total;f+=(f===1&&step>1?step-1:step)){
    const tk=document.createElement('div');tk.className='ng-tl-tick';tk.style.left=tlPct(f-1);
    const s=document.createElement('span');s.textContent=f;s.dataset.noTranslate='1';tk.appendChild(s);ruler.appendChild(tk);
  }
  const keyed=ng.graph.nodes.flatMap(n=>kfPorts(n).map(port=>[n,port]));
  rows.replaceChildren(...keyed.map(([n,port])=>{
    const row=document.createElement('div');row.className='ng-tl-row';
    const nm=document.createElement('span');nm.className='ng-tl-name';nm.title='Seleziona il nodo';
    const nn=document.createElement('span');nn.textContent=nodeLabel(n);if(n.name)nn.dataset.noTranslate='1';nm.appendChild(nn);
    if(n.type!=='value'){const pn=document.createElement('b');pn.textContent=kfPortLabel(n,port);nm.append(' · ',pn)}
    nm.onclick=()=>setSelection([n.id]);
    const lane=document.createElement('div');lane.className='ng-tl-lane';
    const keys=kfOf(n,port);
    if(port!=='text')keys.slice(1).forEach((b,i)=>lane.appendChild(tlSeg(n,port,keys[i],b)));
    keys.forEach(x=>lane.appendChild(tlKey(n,port,x,lane)));
    row.append(nm,lane);return row;
  }));
  $('ngTlHint').classList.toggle('hidden',keyed.length>0);
  const len=$('ngTlLen');if(len!==document.activeElement)len.value=total;
  $('ngTlAuto').disabled=!ng.graph.length;
  $('ngTlLenBox').classList.toggle('hidden',trMode());     // una transizione ha già la sua durata
  tlUpdate();
}
function tlFrameAt(el,clientX){
  const r=el.getBoundingClientRect();
  return Math.max(0,Math.min(tlCount()-1,Math.floor((clientX-r.left)/Math.max(1,r.width)*tlCount())));
}
// Tratto tra due keyframe: disegna la curva scelta; un clic apre il menu per cambiarla.
function tlSeg(n,port,a,b){
  const fa=kfFrame(a,ngFpsCur),fb=kfFrame(b,ngFpsCur),s=document.createElement('button');
  s.type='button';s.className='ng-tl-seg';
  s.style.left=tlPct(fa);s.style.width=((fb-fa)/tlCount()*100)+'%';
  s.title='Curva del tratto: clic per cambiarla';s.setAttribute('aria-haspopup','menu');
  const dir=Math.sign(b.v-a.v),pts=[];            // sale o scende come il valore; piatta se non cambia
  for(let i=0;i<=16;i++){const y=kfCurve(i/16,a.e);pts.push(`${(i/16*100).toFixed(1)},${(10-dir*(y-.5)*14).toFixed(2)}`)}
  s.innerHTML=`<svg viewBox="0 0 100 20" preserveAspectRatio="none" aria-hidden="true"><polyline points="${pts.join(' ')}"/></svg>`;
  s.onclick=()=>tlCurveMenu(s,n,port,a);
  return s;
}
let tlMenuClose=null;
function tlCurveMenu(seg,n,port,a){
  tlMenuClose?.();
  const m=document.createElement('div');m.className='ng-tl-menu';m.setAttribute('role','menu');
  const all=document.createElement('input');all.type='checkbox';
  const btns=KF_CURVES.map(([e,label])=>{
    const b=document.createElement('button');b.type='button';b.setAttribute('role','menuitemradio');
    const on=(a.e||'linear')===e;b.setAttribute('aria-checked',String(on));b.classList.toggle('on',on);
    const ic=document.createElement('span');ic.className='ng-tl-ic';
    ic.innerHTML=`<svg viewBox="0 0 20 20" aria-hidden="true"><polyline points="${Array.from({length:13},(_,i)=>`${2+i/12*16},${(18-kfCurve(i/12,e)*16).toFixed(2)}`).join(' ')}"/></svg>`;
    const tx=document.createElement('span');tx.textContent=label;b.append(ic,tx);
    b.onclick=()=>{const whole=all.checked;close();kfSave(n,port,kfEase(kfOf(n,port),whole?null:a.t,e))};
    return b;
  });
  const lb=document.createElement('label');lb.className='check';lb.append(all,' Tutti i tratti della riga');
  m.append(...btns,lb);document.body.appendChild(m);
  const r=seg.getBoundingClientRect(),w=m.offsetWidth,h=m.offsetHeight;
  m.style.left=Math.max(6,Math.min(innerWidth-w-6,r.left+r.width/2-w/2))+'px';
  m.style.top=(r.top-h-4>6?r.top-h-4:Math.min(innerHeight-h-6,r.bottom+4))+'px';
  const out=e=>{if(!m.contains(e.target))close()};
  function close(){m.remove();document.removeEventListener('pointerdown',out,true);tlMenuClose=null}
  tlMenuClose=close;document.addEventListener('pointerdown',out,true);
  m.onkeydown=e=>{
    if(e.key==='Escape'){close();if(seg.isConnected)seg.focus()}
    else if(e.key==='ArrowDown'||e.key==='ArrowUp'){
      const i=btns.indexOf(document.activeElement);btns[(i+(e.key==='ArrowDown'?1:btns.length-1)+btns.length)%btns.length].focus();
    }else if(e.key!=='Tab'&&e.key!=='Enter'&&e.key!==' ')return;
    else{e.stopPropagation();return}
    e.preventDefault();e.stopPropagation();
  };
  (btns.find(b=>b.classList.contains('on'))||btns[0]).focus();
}
function tlKey(n,port,x,lane){
  const from=kfFrame(x,ngFpsCur),d=document.createElement('div');
  d.className='ng-tl-key';d.style.left=tlPct(from);
  d.title='Clic: vai al frame · trascina: sposta · doppio clic: elimina';
  d.onpointerdown=e=>{if(e.button)return;e.preventDefault();d.setPointerCapture(e.pointerId);tlDrag={x0:e.clientX,to:from,moved:false};tlSeek(from)};
  d.onpointermove=e=>{
    if(!tlDrag)return;
    if(!tlDrag.moved&&Math.abs(e.clientX-tlDrag.x0)<4)return;
    tlDrag.moved=true;d.classList.add('drag');tlDrag.to=tlFrameAt(lane,e.clientX);d.style.left=tlPct(tlDrag.to);
  };
  const end=ok=>{
    if(!tlDrag)return;
    const to=tlDrag.to;tlDrag=null;
    if(ok&&to!==from){tlSeek(to);kfSave(n,port,kfMove(kfOf(n,port),from,to,ngFpsCur))}else if(d.classList.contains('drag'))tlRender();
  };
  d.onpointerup=()=>end(true);d.onpointercancel=()=>end(false);
  d.ondblclick=()=>{tlSeek(from);kfToggle(n,port)};
  return d;
}
function tlCollapse(on){
  $('ngTl').classList.toggle('collapsed',on);
  $('ngTlToggle').textContent=on?'▸':'▾';$('ngTlToggle').setAttribute('aria-expanded',String(!on));
}
{
  const ruler=$('ngTlRuler');let seeking=false;
  ruler.onpointerdown=e=>{
    if(e.button)return;
    e.preventDefault();ruler.focus();  // conferma prima il valore che si stava scrivendo, sul frame di partenza
    seeking=true;ruler.setPointerCapture(e.pointerId);tlSeek(tlFrameAt(ruler,e.clientX));
  };
  ruler.onpointermove=e=>{if(seeking)tlSeek(tlFrameAt(ruler,e.clientX))};
  ruler.onpointerup=ruler.onpointercancel=()=>{seeking=false};
  ruler.onkeydown=e=>{
    const d={ArrowLeft:-1,ArrowDown:-1,ArrowRight:1,ArrowUp:1,PageDown:-10,PageUp:10}[e.key];
    if(d)tlSeek(tlK()+d*(e.shiftKey?10:1));
    else if(e.key==='Home')tlSeek(0);
    else if(e.key==='End')tlSeek(tlCount()-1);
    else if(e.key===' ')tlPlay(ngPaused);
    else return;
    e.preventDefault();
  };
  $('ngTlFirst').onclick=()=>tlSeek(0);
  $('ngTlPrev').onclick=()=>tlSeek(tlK()-1);
  $('ngTlNext').onclick=()=>tlSeek(tlK()+1);
  $('ngTlPlay').onclick=()=>tlPlay(ngPaused);
  $('ngTlLen').onchange=()=>{
    const v=parseInt($('ngTlLen').value,10);
    if(!(v>0)){$('ngTlLen').value=tlCount();return}
    ng.graph.length=kfSec(Math.min(2000,v),ngFpsCur);$('ngTlLen').blur();ngChanged();
  };
  $('ngTlAuto').onclick=()=>{delete ng.graph.length;ngChanged()};
  let off=false;try{off=localStorage.getItem(NG_TL_KEY)==='1'}catch{}
  tlCollapse(off);
  $('ngTlToggle').onclick=()=>{
    const on=!$('ngTl').classList.contains('collapsed');tlCollapse(on);
    try{localStorage.setItem(NG_TL_KEY,on?'1':'0')}catch{}
  };
}

/* ── Transizioni ────────────────────────────────────────────────────────────
   Un grafo con kind:'transition' usa lo stesso editor e lo stesso motore dei grafi, con in più i nodi
   Da (frame uscente), A (frame entrante), Progresso e Mix. L'anteprima li alimenta con due sorgenti di prova. */
let ngTrSrc={from:'p:checker',to:'p:circle'};
const trMode=()=>!!(ng.graph&&ng.graph.kind==='transition');
function trSrcBody(v){return String(v).startsWith('g:')?{kind:'graph',id:Number(String(v).slice(2))}:{kind:'pattern',name:String(v).slice(2)}}
function fillTrSources(){
  for(const [id,key] of [['ngTrFrom','from'],['ngTrTo','to']]){
    const s=$(id);if(!s)continue;s.replaceChildren();
    const og1=document.createElement('optgroup');og1.label='Immagini di prova';
    NG_TR_PATTERNS.forEach(([v,t])=>{const o=document.createElement('option');o.value='p:'+v;o.textContent=t;og1.appendChild(o)});
    s.appendChild(og1);
    if(graphs.length){
      const og2=document.createElement('optgroup');og2.label='Grafi salvati';
      graphs.forEach(g=>{const o=document.createElement('option');o.value='g:'+g.id;o.textContent=g.name;o.dataset.noTranslate='1';og2.appendChild(o)});
      s.appendChild(og2);
    }
    if(![...s.options].some(o=>o.value===ngTrSrc[key]))ngTrSrc[key]=key==='from'?'p:checker':'p:circle';
    s.value=ngTrSrc[key];
  }
}
// Durata della transizione in secondi, a passi di 0,1 (le frecce del campo numerico accumulano errori come 3.7000000000000024)
function trDur(v){const n=parseFloat(v);return Number.isFinite(n)?Math.round(Math.max(0.2,Math.min(10,n))*10)/10:1.5}
function applyKindUI(){
  const on=trMode();
  $('ngPalette').classList.toggle('tr',on);
  const box=$('ngTrBox');if(!box)return;
  box.classList.toggle('hidden',!on);
  if(on){fillTrSources();$('ngTrDur').value=trDur(ng.graph.duration)}
}
function ngTrLoopStart(fps){
  clearInterval(ngLoop);
  const len=ngFrames.length,hold=Math.max(2,Math.round(fps*0.6)),sc=$('ngTrScrub');
  if(sc)sc.max=String(Math.max(0,len-1));
  const show=()=>{const keep=ngK;ngK=Math.min(keep,len-1);drawFrame();if(sc)sc.value=String(ngK);ngK=keep};
  if(!ngPaused)ngK=0;
  show();
  if(len>1)ngLoop=setInterval(()=>{if(ngPaused)return;ngK=(ngK+1)%(len+hold);show()},1000/fps);
}
if($('ngTrFrom')){
  $('ngTrFrom').onchange=()=>{ngTrSrc.from=$('ngTrFrom').value;schedulePreview()};
  $('ngTrTo').onchange=()=>{ngTrSrc.to=$('ngTrTo').value;schedulePreview()};
  $('ngTrDur').onchange=()=>{if(!trMode())return;const v=trDur($('ngTrDur').value);$('ngTrDur').value=v;ng.graph.duration=v;ngChanged()};
  $('ngTrScrub').oninput=()=>tlSeek(Number($('ngTrScrub').value)||0);
  $('ngTrPlay').onclick=()=>tlPlay(true);
}
if($('ngNewTr')){
  Object.entries(NG_TR_PRESETS).forEach(([k,p])=>{const o=document.createElement('option');o.value=k;o.textContent=p.name;$('ngNewTr').appendChild(o)});
  $('ngNewTr').onchange=()=>{
    const k=$('ngNewTr').value;$('ngNewTr').value='';
    const p=NG_TR_PRESETS[k];if(!p)return;
    if(ng.dirty&&!confirm('Hai modifiche non salvate: verranno perse. Continuare?'))return;
    setGraph(null,p.name,JSON.parse(JSON.stringify(p.graph)));fitView();
  };
}
function schedulePreview(){clearTimeout(ngPrevT);ngPrevT=setTimeout(loadGraphPreview,250)}
let ngPreviewSeq=0;   // vale solo la risposta dell'ultima richiesta: una più vecchia e lenta non deve sovrascriverla
async function loadGraphPreview(){
  if(!ng.graph||$('nodesView').classList.contains('hidden'))return;
  const seq=++ngPreviewSeq;
  const [w,h]=$('ngSize').value.split('x').map(Number);
  const fps=Math.min(30,Math.max(1,Number($('ngFps').value)||8));
  
  try{
    const isTr=trMode();
    const d=isTr
      ? await api('/api/transitions/render',{method:'POST',headers:JSONH,body:JSON.stringify({graph:ng.graph,width:w,height:h,fps,duration:Number(ng.graph.duration)||1.5,from_src:trSrcBody(ngTrSrc.from),to_src:trSrcBody(ngTrSrc.to)})})
      : await api('/api/graphs/render',{method:'POST',headers:JSONH,body:JSON.stringify({graph:ng.graph,width:w,height:h,fps})});
    if(seq!==ngPreviewSeq)return;
    // In pausa il cursore resta dov'è; se sono cambiati gli FPS resta allo stesso istante.
    ngK=ngPaused?Math.max(0,Math.min(d.frames.length-1,Math.round(ngK*fps/ngFpsCur))):0;
    ngFpsCur=fps;
    ngFrames=d.frames;ngW=d.width;ngH=d.height;ngPal=d.palette;ngVals=d.values||{};renderGraphPalette();
    tlRender();
    ngExternalRevision=d.external_revision??ngExternalRevision;
    ngExternalSpecs=d.external_specs||[];
    ngHaStatus=d.ha_status||{};Object.keys(ngHaStatus).forEach(refreshHaState);
    const externalSignature=(inputs)=>JSON.stringify(ngExternalSpecs.map(spec=>{
      const rec=inputs?.[spec.key], timeout=Math.max(0,Number(spec.timeout)||0), now=Date.now()/1000;
      const fresh=!!rec&&(timeout===0||now-Number(rec.updated_at||0)<=timeout);
      return [spec.id,fresh];
    }));
    ngExternalSignature=externalSignature(d.external_state||{});
    if(ngExternalSpecs.length && !ngExternalPoll){
      ngExternalPoll=setInterval(async()=>{
        if(ngExternalPollBusy || !ng.graph || $('nodesView').classList.contains('hidden'))return;
        ngExternalPollBusy=true;
        try{
          const state=await api('/api/inputs');
          if(state.ha)haStatusUpdate(state.ha);
          const signature=externalSignature(state.inputs||{});
          if(state.revision!==ngExternalRevision || signature!==ngExternalSignature)schedulePreview();
          ngExternalRevision=state.revision; ngExternalSignature=signature;
        }catch(e){}finally{ngExternalPollBusy=false;}
      },500);
    }else if(!ngExternalSpecs.length && ngExternalPoll){clearInterval(ngExternalPoll);ngExternalPoll=null;ngExternalRevision=-1;ngExternalSignature=null;ngExternalSpecs=[];}
    ngAlgoErr=d.algo_errors||{};refreshAlgoStatus();
    ngCycleSec=d.cycle_sec||0;
    $('ngInfo').textContent=(isTr?`${d.total} frame · ${trDur(ng.graph.duration)} s`:`${d.total} frame per ciclo`+(d.total>ngFrames.length?` (anteprima dei primi ${ngFrames.length})`:''))+' · anteprima a colori'
      +(d.warnings&&d.warnings.length?' · ⚠ '+d.warnings.join('; '):'');
    clearInterval(ngLoop); drawFrame();
    if(isTr)ngTrLoopStart(fps);
    else if(ngFrames.length>1)ngLoop=setInterval(()=>{if(ngPaused)return;ngK=(ngK+1)%ngFrames.length;drawFrame()},1000/fps);
    if(graphHasSeconds()){
      if(!ngSecLoop)ngSecLoop=setInterval(loadGraphPreview,1000);
    }else if(ngSecLoop){ clearInterval(ngSecLoop);ngSecLoop=null; }
  }catch(e){if(seq!==ngPreviewSeq)return;$('ngInfo').textContent='Anteprima non disponibile: '+e.message;if(algoEditId)setAlgoMsg('Anteprima non disponibile: '+e.message,true)}
}
function drawFrame(){ paintFrame($('ngPreview'),Math.max(160,($('ngPreviewPanel').clientWidth||268)-30));   // segue la larghezza del pannello
  if(algoEditId) paintFrame($('algoPrev'),270);
  tlUpdate(); }
function paintFrame(cv,maxPx){
  if(!ngFrames.length||!cv||!cv.getContext)return;
  const ctx=cv.getContext('2d');if(!ctx)return;
  const sc=Math.max(8,Math.min(24,Math.floor(maxPx/ngW)));
  if(cv.width!==ngW*sc||cv.height!==ngH*sc){cv.width=ngW*sc;cv.height=ngH*sc}
  ctx.fillStyle='#000';ctx.fillRect(0,0,cv.width,cv.height);
  const f=ngFrames[ngK%ngFrames.length]; if(!f)return;
  for(let i=0;i<ngW*ngH;i++){
    const k=parseInt(f[i],16);
    if(k>0){ctx.fillStyle=ngPal[k]||'#fff';ctx.fillRect((i%ngW)*sc+1,Math.floor(i/ngW)*sc+1,sc-2,sc-2)}
  }
}
/* ── Editor dello script del nodo Algoritmico ───────────────────────────── */
let algoT=null;
function algoLines(n){return String((n.params&&n.params.script)||'').split('\n').length}
function algoInfoText(n){const p=n.params||{};return `${algoLines(n)} righe · ${p.w??8}×${p.h??8} · ${p.frames??32} frame`}
function refreshAlgoInfo(id){
  const n=ng.graph.nodes.find(x=>x.id===id);if(!n)return;
  document.querySelectorAll('#ngInner [data-algo-info]').forEach(e=>{if(e.dataset.algoInfo===id)e.textContent=algoInfoText(n)});
}
function refreshAlgoStatus(){
  document.querySelectorAll('#ngInner [data-algo-status]').forEach(e=>{
    const m=ngAlgoErr[e.dataset.algoStatus];e.textContent=m?'⚠ '+m:'';
  });
  if(algoEditId){
    const m=ngAlgoErr[algoEditId];
    setAlgoMsg(m?m:'✓ Nessun errore',!!m);
    updateGutter();
  }
}
function setAlgoMsg(text,isErr){const e=$('algoErr');e.textContent=text;e.classList.toggle('ok',!isErr)}
function algoErrLine(){
  const m=algoEditId&&ngAlgoErr[algoEditId];const r=m&&/riga (\d+)/.exec(m);return r?Number(r[1]):0;
}
function updateGutter(){
  const ta=$('algoText'),g=$('algoGutter');
  const n=ta.value.split('\n').length,bad=algoErrLine();
  let h='';for(let i=1;i<=n;i++)h+=i===bad?`<div class="err">${i}</div>`:`<div>${i}</div>`;
  g.innerHTML=h;g.style.paddingBottom=ta.clientHeight+'px';g.scrollTop=ta.scrollTop;
}
function algoInsert(ta,text){
  // execCommand mantiene la cronologia di annulla/ripeti; se non c'è si ripiega su setRangeText
  let done=false;
  try{done=typeof document.execCommand==='function'&&document.execCommand('insertText',false,text)}catch{}
  if(!done){
    ta.setRangeText(text,ta.selectionStart,ta.selectionEnd,'end');
    ta.dispatchEvent(new Event('input'));
  }
}
function algoIndent(ta,back){
  const v=ta.value,s=ta.selectionStart,e=ta.selectionEnd;
  if(s===e&&!back){algoInsert(ta,'    ');return}
  const ls=v.lastIndexOf('\n',s-1)+1;
  const end0=(e>s&&v[e-1]==='\n')?e-1:e;
  let le=v.indexOf('\n',end0);if(le<0)le=v.length;
  let dStart=0,dTotal=0;
  const out=v.slice(ls,le).split('\n').map((ln,i)=>{
    if(!back){if(i===0)dStart=4;dTotal+=4;return '    '+ln}
    const m=/^( {1,4}|\t)/.exec(ln),r=m?m[0].length:0;
    if(i===0)dStart=-r;dTotal-=r;return ln.slice(r);
  }).join('\n');
  ta.setSelectionRange(ls,le);algoInsert(ta,out);
  ta.setSelectionRange(Math.max(ls,s+dStart),e+dTotal);
}
function openAlgoEditor(id){
  const n=ng.graph.nodes.find(x=>x.id===id);if(!n)return;
  algoEditId=id;
  $('algoTitle').textContent='SCRIPT · '+nodeLabel(n).toUpperCase();
  const ta=$('algoText');ta.value=n.params.script||'';
  const as=$('algoSize');as.replaceChildren(...[...$('ngSize').options].map(o=>new Option(o.text,o.value)));as.value=$('ngSize').value;
  $('algoModal').classList.remove('hidden');document.body.style.overflow='hidden';
  const m=ngAlgoErr[id];setAlgoMsg(m?m:'✓ Nessun errore',!!m);
  updateGutter();drawFrame();ta.focus();ta.setSelectionRange(0,0);ta.scrollTop=0;
}
function closeAlgoEditor(){
  if(!algoEditId)return;
  const id=algoEditId;algoEditId=null;
  $('algoModal').classList.add('hidden');document.body.style.overflow='';
  refreshAlgoInfo(id);refreshAlgoStatus();
}
(function initAlgoEditor(){
  const ta=$('algoText'),sel=$('algoExamples');
  Object.entries(ALGO_EXAMPLES).forEach(([k,v])=>{const o=document.createElement('option');o.value=k;o.textContent=v.name;sel.appendChild(o)});
  ta.addEventListener('input',()=>{
    const n=ng.graph.nodes.find(x=>x.id===algoEditId);if(!n)return;
    n.params.script=ta.value;ngChanged();updateGutter();refreshAlgoInfo(n.id);
    setAlgoMsg('…',false);
  });
  ta.addEventListener('scroll',()=>{$('algoGutter').scrollTop=ta.scrollTop});
  ta.addEventListener('keydown',e=>{
    if(e.key==='Tab'){e.preventDefault();algoIndent(ta,e.shiftKey);return}
    if(e.key==='Enter'&&!e.shiftKey&&!e.ctrlKey&&!e.metaKey&&!e.altKey){
      const v=ta.value,s=ta.selectionStart,ls=v.lastIndexOf('\n',s-1)+1,line=v.slice(ls,s);
      const ind=/^[ \t]*/.exec(line)[0],extra=/:\s*$/.test(line.replace(/#.*$/,''))?'    ':'';
      e.preventDefault();algoInsert(ta,'\n'+ind+extra);
    }
  });
  sel.onchange=()=>{
    const ex=ALGO_EXAMPLES[sel.value];sel.value='';
    if(!ex)return;
    if(ta.value.trim()&&!confirm(`Sostituire lo script attuale con l'esempio «${ex.name}»?`))return;
    ta.focus();ta.select();algoInsert(ta,ex.code);ta.setSelectionRange(0,0);ta.scrollTop=0;
  };
  $('algoSize').onchange=()=>{$('ngSize').value=$('algoSize').value;schedulePreview()};
  $('algoClose').onclick=closeAlgoEditor;
  $('algoModal').addEventListener('mousedown',e=>{if(e.target===$('algoModal'))closeAlgoEditor()});
  document.addEventListener('keydown',e=>{if(e.key==='Escape'&&algoEditId){e.preventDefault();closeAlgoEditor()}});
  window.addEventListener('resize',()=>{if(algoEditId)updateGutter()});
})();

async function playOnBoard(){
  const dev=$('ngBoard').value;if(!dev){ngStatus('Scegli una board.');return}
  try{
    const base={device_id:Number(dev),graph:ng.graph,fps:Math.min(30,Math.max(1,Number($('ngFps').value)||8)),color:$('ngColor').value,use_palette:true};
    if(trMode()){      // transizione: gira in loop con le stesse sorgenti di prova dell'anteprima
      await api('/api/transitions/play',{method:'POST',headers:JSONH,body:JSON.stringify({...base,duration:Number(ng.graph.duration)||1.5,from_src:trSrcBody(ngTrSrc.from),to_src:trSrcBody(ngTrSrc.to)})});
      ngStatus('Transizione in loop sulla board (prova).');
    }else{
      await api('/api/graph/play',{method:'POST',headers:JSONH,body:JSON.stringify(base)});
      ngStatus('In onda sulla board (prova).');
    }
    setTimeout(async()=>{try{const st=(await api('/api/playlists/status'))[dev];if(st&&st.error)ngStatus('⚠ '+st.error)}catch{}},1800);
  }catch(e){ngStatus('Errore: '+e.message)}
}
async function stopOnBoard(){
  const dev=$('ngBoard').value;if(!dev)return;
  try{await api('/api/stop',{method:'POST',headers:JSONH,body:JSON.stringify({device_id:Number(dev)})});ngStatus('Prova fermata.')}
  catch(e){ngStatus('Errore: '+e.message)}
}
async function openNodesView(){
  await loadPalette();await loadGraphs();await loadCredentials();await loadFonts();
  fillSelect($('ngBoard'),devices,$('ngBoard').value,'Scegli una board…');
  if(!ng.graph){
    if(graphs.length){try{const g=await api('/api/graphs/'+graphs[0].id);setGraph(g.id,g.name,g.graph)}catch{setGraph(null,'Nuovo grafo',defaultGraph())}}
    else setGraph(null,'Nuovo grafo',defaultGraph());
  }else{renderNodes();schedulePreview()}
  requestAnimationFrame(()=>{fitView();layoutPorts();drawWires();});
  clearInterval(ngMinute);ngMinute=setInterval(schedulePreview,30000);
  startTick();
}

/* PALINSESTO */
let plItems=[],plDirty=false,plPollTimer=null;
// "Solo": test momentaneo. Le righe in Solo (anche più di una, anche non salvate) vanno in onda in ciclo sulla board,
// con le loro transizioni, al posto del palinsesto. Non cambia niente nelle righe e non si salva nel database:
// il server riceve gli elementi con PUT .../playlist/test, ripetuto ogni PL_SOLO_PING ms finché il test è attivo.
// Il test finisce togliendo tutti i Solo, cambiando board o sezione, ricaricando la pagina (o se la pagina
// smette di confermarlo): la board torna com'era prima del test.
const PL_SOLO_PING=4000;
let plSoloSet=new Set(),plSoloDid=null,plSoloTimer=null,plSoloSending=false;
const plSoloOn=()=>plSoloSet.size>0;
async function plSoloSend(){
  if(!plSoloOn()||!plSoloDid||plSoloSending)return;
  const items=plItems.filter(x=>plSoloSet.has(x));
  if(!items.length){plSoloClear();return}
  plSoloSending=true;
  try{await api(`/api/devices/${plSoloDid}/playlist/test`,{method:'PUT',headers:JSONH,body:JSON.stringify({items})})}
  catch(e){$('plStatus').textContent='Test Solo non avviato: '+e.message;plSoloClear(false);renderPlaylist()}
  finally{plSoloSending=false}
}
function plSolo(it){
  if(plSoloSet.has(it))plSoloSet.delete(it);else plSoloSet.add(it);
  if(plSoloOn()){
    plSoloDid=plDid();
    if(!plSoloTimer)plSoloTimer=setInterval(plSoloSend,PL_SOLO_PING);
    plSoloSend();$('plStatus').textContent='Test Solo: in onda solo le righe scelte (non viene salvato niente).';
  }else{plSoloClear();$('plStatus').textContent='Test Solo finito: la board è tornata com\'era.'}
  renderPlaylist();pollStatus();
}
// Chiude il test. notify=false quando il server lo ha già chiuso (Avvia/Ferma normali, errore).
function plSoloClear(notify=true){
  const did=plSoloDid;
  plSoloSet=new Set();plSoloDid=null;
  if(plSoloTimer){clearInterval(plSoloTimer);plSoloTimer=null}
  if(notify&&did)api(`/api/devices/${did}/playlist/test/stop`,{method:'POST'}).catch(()=>{});
}
// Ricaricando o chiudendo la pagina il test si ferma subito (altrimenti scadrebbe da solo dopo qualche secondo).
window.addEventListener('pagehide',()=>{if(plSoloDid&&plSoloOn())navigator.sendBeacon(`/api/devices/${plSoloDid}/playlist/test/stop`)});
const plDid=()=>$('plDevice').value;
/* FASCE ORARIE: plSlotId 0 = palinsesto base, >0 = id della fascia selezionata */
let plSlotId=0,plSlots=[],plActiveSlot=0;
const PL_DAYS=['Lun','Mar','Mer','Gio','Ven','Sab','Dom'];
const plSlotQ=()=>plSlotId?`?slot_id=${plSlotId}`:'';
function slotDaysText(mask){
  if(mask===127)return 'ogni giorno';
  if(mask===31)return 'lun–ven';
  if(mask===96)return 'sab–dom';
  return PL_DAYS.filter((_,i)=>mask&(1<<i)).join(' ');
}
function slotLabel(s){return `${s.active?'● ':''}${s.enabled?'':'(off) '}${s.name} · ${s.start}–${s.end} · ${slotDaysText(s.days)}${s.items?'':' · vuota'}`}
async function loadSlots(keep){
  if(!plDid())return;
  try{
    const r=await api(`/api/devices/${plDid()}/slots`);
    plSlots=r.slots;plActiveSlot=r.active_slot_id;
    if(keep!==undefined)plSlotId=keep;
    if(plSlotId&&!plSlots.some(s=>s.id===plSlotId))plSlotId=0;
    const sel=$('plSlot');sel.replaceChildren();
    const base=document.createElement('option');base.value='0';
    base.textContent=`${plActiveSlot===0?'● ':''}Palinsesto base (quando nessuna fascia è attiva)`;sel.appendChild(base);
    plSlots.forEach(s=>{const o=document.createElement('option');o.value=String(s.id);o.textContent=slotLabel(s);sel.appendChild(o)});
    sel.value=String(plSlotId);
    renderSlotForm();
  }catch(e){$('plStatus').textContent='Errore caricamento fasce: '+e.message}
}
function renderSlotForm(){
  const s=plSlots.find(x=>x.id===plSlotId);
  $('plSlotForm').classList.toggle('hidden',!s);
  ['plSlotDel','plSlotUp','plSlotDown'].forEach(id=>$(id).disabled=!s);
  if(!s)return;
  $('plSlotName').value=s.name;$('plSlotStart').value=s.start;$('plSlotEnd').value=s.end;$('plSlotEnabled').checked=s.enabled;
  const box=$('plSlotDays');
  if(!box.children.length){PL_DAYS.forEach((d,i)=>{const l=document.createElement('label'),c=document.createElement('input');c.type='checkbox';c.dataset.bit=i;l.append(c,document.createTextNode(d));box.appendChild(l)})}
  box.querySelectorAll('input').forEach(c=>{c.checked=!!(s.days&(1<<Number(c.dataset.bit)))});
}
async function selectSlot(id){
  plSlotId=id;renderSlotForm();await loadPlaylist();
}
async function newSlot(){
  if(plDirty&&!confirm('Hai modifiche non salvate: verranno perse. Continuare?'))return;
  try{
    const s=await api(`/api/devices/${plDid()}/slots`,{method:'POST',headers:JSONH,body:JSON.stringify({name:'Nuova fascia',start:'08:00',end:'18:00',days:127,enabled:true})});
    await loadSlots(s.id);await loadPlaylist();$('plStatus').textContent='Fascia creata: imposta orari e aggiungi gli elementi.';
  }catch(e){$('plStatus').textContent='Errore: '+e.message}
}
async function saveSlot(){
  const s=plSlots.find(x=>x.id===plSlotId);if(!s)return;
  let days=0;$('plSlotDays').querySelectorAll('input').forEach(c=>{if(c.checked)days|=1<<Number(c.dataset.bit)});
  if(!days){$('plStatus').textContent='Scegli almeno un giorno.';return}
  const body={name:$('plSlotName').value.trim(),start:$('plSlotStart').value||'00:00',end:$('plSlotEnd').value||'00:00',days,enabled:$('plSlotEnabled').checked};
  try{
    await api(`/api/devices/${plDid()}/slots/${plSlotId}`,{method:'PUT',headers:JSONH,body:JSON.stringify(body)});
    await loadSlots();$('plStatus').textContent='Fascia salvata.';pollStatus();
  }catch(e){$('plStatus').textContent='Errore salvataggio fascia: '+e.message}
}
async function deleteSlot(){
  const s=plSlots.find(x=>x.id===plSlotId);if(!s)return;
  if(!confirm(`Eliminare la fascia "${s.name}" e i suoi elementi?`))return;
  try{
    await api(`/api/devices/${plDid()}/slots/${plSlotId}`,{method:'DELETE'});
    plDirty=false;await loadSlots(0);await loadPlaylist();$('plStatus').textContent='Fascia eliminata.';pollStatus();
  }catch(e){$('plStatus').textContent='Errore: '+e.message}
}
async function moveSlot(dir){
  const i=plSlots.findIndex(x=>x.id===plSlotId),j=i+dir;if(i<0||j<0||j>=plSlots.length)return;
  const ids=plSlots.map(x=>x.id);[ids[i],ids[j]]=[ids[j],ids[i]];
  try{await api(`/api/devices/${plDid()}/slots/order`,{method:'PUT',headers:JSONH,body:JSON.stringify({ids})});await loadSlots();pollStatus()}
  catch(e){$('plStatus').textContent='Errore: '+e.message}
}
function fillSelect(sel,list,keep,empty){
  sel.replaceChildren();
  if(empty){const o=document.createElement('option');o.value='';o.textContent=empty;sel.appendChild(o)}
  list.forEach(d=>{const o=document.createElement('option');o.value=d.id;o.textContent=d.name;o.dataset.noTranslate='1';sel.appendChild(o)});
  if(keep&&list.some(d=>String(d.id)===String(keep)))sel.value=keep;
}
// Pulsanti delle board nel palinsesto (il <select id="plDevice"> nascosto resta la fonte del valore).
// Il riquadro della board è un <div> (non un <button>) perché contiene il pulsante Avvia/Ferma.
let plBoardOnAir={},plBoardRunning={},plBoardOffline={};
function renderPlBoardButtons(){
  const box=$('plBoardBtns');if(!box)return;box.replaceChildren();
  devices.forEach(d=>{
    const b=document.createElement('div');b.className='board-btn'+(String(d.id)===plDid()?' active':'');
    b.tabIndex=0;b.setAttribute('role','button');
    b.dataset.id=d.id;b.title=`${d.name} · ${d.host}:${d.port}`;
    const off=!!plBoardOffline[d.id];
    const dot=document.createElement('span');dot.className='bdot'+(off?' off':plBoardOnAir[d.id]?' on':'');
    dot.title=off?'Non raggiungibile':plBoardOnAir[d.id]?'In onda':'Fermo';
    const n=document.createElement('span');n.className='bn';n.textContent=d.name;n.dataset.noTranslate='1';
    const sub=document.createElement('span');sub.className='bs';const en=getAppLanguage()==='en';sub.textContent=`${d.width}×${d.height} · ${d.color?(en?'color':'colori'):'mono'}`;sub.dataset.noTranslate='1';
    const run=!!plBoardRunning[d.id];
    const tg=document.createElement('button');tg.type='button';tg.className='btog'+(run?' on':'');
    tg.textContent=run?'■ Ferma':'▶ Avvia';
    tg.title=run?'Ferma il palinsesto di questa board':'Avvia il palinsesto di questa board';
    tg.onclick=e=>{e.stopPropagation();togglePlBoard(String(d.id),tg)};
    b.append(dot,boardIconEl(d.icon),n,sub,tg);
    b.onclick=()=>switchPlBoard(String(d.id));
    b.onkeydown=e=>{if(e.target===b&&(e.key==='Enter'||e.key===' ')){e.preventDefault();switchPlBoard(String(d.id))}};
    box.appendChild(b);
  });
}
// Avvia/ferma il palinsesto di una board direttamente dal suo riquadro.
// Per la board in modifica si usano startPlaylist/stopPlaylist (che salvano prima le modifiche).
async function togglePlBoard(id,btn){
  const run=!!plBoardRunning[id];
  btn.disabled=true;
  if(id===plDid()){await(run?stopPlaylist():startPlaylist());btn.disabled=false;return}
  const d=devices.find(x=>String(x.id)===id);
  try{
    await api(`/api/devices/${id}/playlist/${run?'stop':'start'}`,{method:'POST'});
    $('plStatus').textContent=(run?'Palinsesto fermato: ':'Palinsesto avviato: ')+(d?d.name:id);
  }catch(e){$('plStatus').textContent='Errore: '+e.message}
  btn.disabled=false;pollStatus();
}
async function switchPlBoard(id){
  if(id===plDid())return;
  if(plDirty&&!confirm('Hai modifiche non salvate: verranno perse. Continuare?'))return;
  $('plDevice').value=id;plPrev=plDid();renderPlBoardButtons();
  fillSources();await loadSlots(0);await loadPlaylist();$('plStatus').textContent='';pollStatus();
}
function fillSources(){ fillSelect($('plSource'),devices.filter(d=>String(d.id)!==plDid()),$('plSource').value,'Scegli una board…'); }
function fillTransitionOptions(sel,current){
  const none=document.createElement('option');none.value='0';none.textContent='Nessuna';sel.appendChild(none);
  transitions.forEach(t=>{
    const o=document.createElement('option');o.value=String(t.id);o.textContent=t.name;o.dataset.noTranslate='1';sel.appendChild(o);
  });
  if(current&&!transitions.some(t=>Number(t.id)===current)){
    const o=document.createElement('option');o.value=String(current);o.textContent=missingGraphLabel(current,'','transizione non trovata');sel.appendChild(o);
  }
}
// key: 'transition_id' (ingresso) oppure 'transition_out_id' (uscita)
function makePlaylistTransitionSelect(it,onChange,key='transition_id'){
  const sel=document.createElement('select');
  const current=Number(it[key])||0;
  fillTransitionOptions(sel,current);
  sel.value=String(current);
  sel.onchange=()=>{it[key]=Number(sel.value)||0;onChange()};
  return sel;
}
// Ingresso, bottone «copia l'ingresso sull'uscita», uscita: tre campi affiancati nella riga.
function makePlaylistTransitionFields(it,onChange,fieldFn){
  const tin=makePlaylistTransitionSelect(it,onChange,'transition_id');
  const tout=makePlaylistTransitionSelect(it,onChange,'transition_out_id');
  const copy=document.createElement('button');copy.type='button';copy.className='trcopy';copy.textContent='→';
  copy.title="Copia la transizione in ingresso su quella in uscita";
  copy.onclick=()=>{
    it.transition_out_id=Number(it.transition_id)||0;
    if(![...tout.options].some(o=>o.value===String(it.transition_out_id))){tout.replaceChildren();fillTransitionOptions(tout,it.transition_out_id)}
    tout.value=String(it.transition_out_id);onChange();
  };
  return [fieldFn('TRANSIZIONE IN INGRESSO',tin,'tr'),fieldFn('',copy,'trbtn'),fieldFn('TRANSIZIONE IN USCITA',tout,'tr')];
}
// Inizio e overlay: al massimo una riga per palinsesto (anche la stessa per entrambi).
// rerender ridisegna l'elenco, perché accenderne uno lo spegne sulle altre righe.
function makePlaylistFlagFields(it,items,onChange,rerender,fieldFn){
  const flag=(key,label,title)=>{
    const cb=document.createElement('input');cb.type='checkbox';cb.checked=!!it[key];cb.title=title;
    cb.onchange=()=>{if(cb.checked)items.forEach(x=>{x[key]=false});it[key]=cb.checked;onChange();rerender()};
    return fieldFn(label,cb,'chk');
  };
  const select=(key,opts,title,after)=>{
    const s=document.createElement('select');s.title=title;
    opts.forEach(([v,t])=>{const o=document.createElement('option');o.value=v;o.textContent=t;s.appendChild(o)});
    s.value=it[key]||opts[0][0];s.onchange=()=>{it[key]=s.value;onChange();after?.()};
    return s;
  };
  const out=[flag('first_item','INIZIO','Il palinsesto parte da questo elemento, anche con la riproduzione casuale. Una sola riga può averlo.')];
  // Con anche il flag Overlay l'elemento resta comunque fuori dal giro: la scelta non serve
  if(it.first_item&&!it.overlay)
    out.push(fieldFn('DOPO L\'AVVIO',select('first_mode',[['keep','Resta nel giro'],['once','Non torna più']],
      'Resta nel giro con gli altri elementi, oppure va in onda solo all\'avvio del palinsesto e al cambio di fascia oraria.'),'ovl'));
  if(itemType(it)==='pause')return out;
  out.push(flag('overlay','OVERLAY','Resta sovrapposto a tutti gli altri elementi, fuori dal giro: i pixel spenti sono trasparenti. Una sola riga può averlo.'));
  if(!it.overlay)return out;
  out.push(fieldFn('OVERLAY VISIBILE',select('overlay_len',[['always','Sempre'],['time','Per la durata (s)'],['cycle','Un ciclo']],
    'Un ciclo = una volta tutta l\'animazione o lo scorrimento del testo. Se il contenuto è fermo (testo corto, orologio) vale la durata.',rerender),'ovl'));
  if((it.overlay_len||'always')!=='always')
    out.push(fieldFn('OVERLAY APPARE',select('overlay_mode',[['start','Solo all\'avvio'],['each','A ogni elemento']],
      'Una volta sola quando parte il palinsesto, oppure all\'inizio di ogni elemento.'),'ovl'));
  return out;
}
// Barra sopra le righe: imposta la stessa transizione (ingresso e/o uscita) su tutte le righe che non sono pause.
// Il menu mostra il valore comune, oppure «Diverse» se le righe non coincidono.
function renderTransitionBulkBar(box,items,onApply){
  box.replaceChildren();
  const rows=items.filter(it=>itemType(it)!=='pause');
  if(!rows.length){box.classList.add('hidden');return}
  box.classList.remove('hidden');
  const title=document.createElement('span');title.className='trall-title';title.textContent='Per tutte le righe';
  box.appendChild(title);
  [['transition_id','IN INGRESSO'],['transition_out_id','IN USCITA']].forEach(([key,label])=>{
    const vals=new Set(rows.map(it=>Number(it[key])||0));
    const sel=document.createElement('select');
    const mixed=vals.size>1;
    if(mixed){const o=document.createElement('option');o.value='';o.textContent='Diverse';sel.appendChild(o)}
    fillTransitionOptions(sel,mixed?0:[...vals][0]);
    sel.value=mixed?'':String([...vals][0]);
    sel.onchange=()=>{
      if(sel.value==='')return;
      const v=Number(sel.value)||0;
      rows.forEach(it=>{it[key]=v});
      onApply();
    };
    const w=document.createElement('div');w.className='f';
    const l=document.createElement('label');l.textContent=label;
    w.append(l,sel);box.appendChild(w);
  });
  // Movimento fluido (subpixel): vale per le righe Grafo, le uniche che lo usano.
  const graphRows=rows.filter(it=>itemType(it)==='graph');
  if(graphRows.length){
    const vals=new Set(graphRows.map(it=>!!it.subpixel));
    const sel=document.createElement('select');
    if(vals.size>1){const o=document.createElement('option');o.value='';o.textContent='Diverse';sel.appendChild(o)}
    [['1','Sì'],['0','No']].forEach(([v,t])=>{const o=document.createElement('option');o.value=v;o.textContent=t;sel.appendChild(o)});
    sel.value=vals.size>1?'':([...vals][0]?'1':'0');
    sel.title='Movimento fluido: quando un elemento si sposta di frazioni di pixel, i LED vicini si accendono a luminosità parziale invece di saltare di un pixel. Solo per i grafi e solo sulle board a colori.';
    sel.onchange=()=>{
      if(sel.value==='')return;
      graphRows.forEach(it=>{it.subpixel=sel.value==='1'});
      onApply();
    };
    const w=document.createElement('div');w.className='f';
    const l=document.createElement('label');l.textContent='SUBPIXEL (GRAFI)';
    w.append(l,sel);box.appendChild(w);
  }
}
async function openPlaylistView(){
  $('plStatus').textContent='';
  const keep=plDid()||$('device').value;
  fillSelect($('plDevice'),devices,keep);
  renderPlBoardButtons();
  if(!devices.length){plItems=[];renderPlaylist();$('plRun').textContent='';$('plStatus').textContent='Nessuna board: aggiungila da ⚙ Impostazioni.';return}
  fillSources();
  await loadGraphs();
  await loadSlots(plSlotId);
  await loadPlaylist();
  pollStatus();
  if(!plPollTimer)plPollTimer=setInterval(pollStatus,3000);
}
async function loadPlaylist(){
  if(!plDid())return;
  try{plSoloClear();plItems=await api(`/api/devices/${plDid()}/playlist${plSlotQ()}`);plDirty=false;renderPlaylist();loadPlPause()}
  catch(e){$('plStatus').textContent='Errore caricamento: '+e.message}
}
function field(cls,label,el){
  const w=document.createElement('div');w.className='f '+cls;
  const l=document.createElement('label');l.textContent=label;w.append(l,el);return w;
}
function numInput(it,key,min,max){
  const i=document.createElement('input');i.type='number';i.min=min;i.max=max;i.value=it[key];
  i.onchange=()=>{const v=Math.min(max,Math.max(min,Number(i.value)||min));i.value=v;it[key]=v;plDirty=true;if(key==='duration')it.auto_duration=false};
  return i;
}
function iconBtn(text,fn,title){ const b=document.createElement('button');b.type='button';b.textContent=text;b.title=title;b.onclick=fn;return b; }
const plIsColor=()=>!!devices.find(d=>String(d.id)===plDid())?.color;
const plWidth=()=>devices.find(d=>String(d.id)===plDid())?.width||8;
const plHeight=()=>devices.find(d=>String(d.id)===plDid())?.height||8;
// Ingrandimenti proposti nei palinsesti: 8×8 → 16×16 → 32×32
const PL_ZOOMS=[1,2,4];
const zoomValue=s=>Number(s)>=4?4:Number(s)>1?2:1;
const itemType=it=>it.type||'animation';
function autoDuration(it){ const px=(it.text||'').length*6,W=plWidth(); return px<=W?5:Math.min(86400,Math.ceil((px+W)/Math.max(1,it.fps||8))+1); }
let plFlash=-1;
function renderPlTransitionBar(){ renderTransitionBulkBar($('plTrAll'),plItems,()=>{plDirty=true;renderPlaylist()}); }
function renderApiPlTransitionBar(){ renderTransitionBulkBar($('apiPlTrAll'),apiPlItems,()=>{apiPlDirty=true;renderApiPlItems()}); }
function renderPlaylist(){
  const box=$('plItems');box.replaceChildren();
  renderPlTransitionBar();
  const bd=devices.find(d=>String(d.id)===plDid());
  $('plBoardInfo').textContent=bd?`Board: ${bd.width}×${bd.height} · ${bd.color?'a colori':'monocromatica'}${bd.rotate?' · orientamento ruotato 180°':''}`:'';
  $('plNote').classList.toggle('hidden',!plIsColor());
  $('plAutostart').checked=!!bd?.autostart;$('plAutostart').disabled=!bd;
  $('plShuffle').checked=!!bd?.shuffle;$('plShuffle').disabled=!bd;
  $('plAck').checked=!!bd?.ack;$('plAck').disabled=!bd;
  if(!plItems.length){const p=document.createElement('p');p.className='muted';p.textContent='Palinsesto vuoto.';box.appendChild(p);return}
  plItems.forEach((it,i)=>{
    const t=itemType(it);
    const row=document.createElement('div');row.className='plrow'+(i===plFlash?' moved':'')+(it.enabled===false?' off':'')+(plSoloSet.has(it)?' solo':(plSoloOn()?' nosolo':''));
    const pos=document.createElement('input');pos.type='number';pos.min=1;pos.max=plItems.length;pos.value=i+1;pos.title='Posizione';
    pos.onchange=()=>{const n=parseInt(pos.value,10);if(isNaN(n)){pos.value=i+1;return}moveTo(i,n-1)};
    pos.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();pos.blur()}};
    const dur=numInput(it,'duration',1,86400);
    const fps=numInput(it,'fps',1,30);
    fps.addEventListener('change',()=>{if(t==='text'&&it.auto_duration){it.duration=autoDuration(it);dur.value=it.duration}});
    const bri=numInput(it,'brightness',1,100);
    const col=document.createElement('input');col.type='color';col.value=it.color;
    col.oninput=()=>{it.color=col.value;plDirty=true};
    const rot=document.createElement('input');rot.type='checkbox';rot.checked=!!bd?.rotate||!!it.rotate;
    rot.disabled=!!bd?.rotate;
    rot.title=bd?.rotate?'Rotazione già attiva nelle impostazioni della board.':'Ruota questo elemento di 180°.';
    rot.onchange=()=>{it.rotate=rot.checked;plDirty=true};
    let first;
    if(t==='animation'){
      const sel=document.createElement('select');
      animations.forEach(a=>{const o=document.createElement('option');o.value=a.id;o.textContent=a.name;sel.appendChild(o)});
      if(!animations.some(a=>Number(a.id)===it.animation_id)){const o=document.createElement('option');o.value=it.animation_id;o.textContent=`#${it.animation_id} (non trovata)`;sel.appendChild(o)}
      sel.value=it.animation_id; sel.onchange=()=>{it.animation_id=Number(sel.value);plDirty=true;renderPlaylist()};
      first=field('anim','ANIMAZIONE',sel);
    }else if(t==='text'){
      const tx=document.createElement('input');tx.type='text';tx.maxLength=120;tx.value=it.text||'';tx.placeholder='Scrivi il testo…';
      tx.oninput=()=>{it.text=tx.value;plDirty=true;if(it.auto_duration){it.duration=autoDuration(it);dur.value=it.duration}};
      first=field('anim','TESTO',tx);
    }else if(t==='graph'){
      const gs=document.createElement('select');
      graphs.forEach(g=>{const o=document.createElement('option');o.value=g.id;o.textContent=g.name;gs.appendChild(o)});
      if(!graphs.some(g=>g.id===it.graph_id)){const o=document.createElement('option');o.value=it.graph_id;o.textContent=missingGraphLabel(it.graph_id);gs.appendChild(o)}
      gs.value=it.graph_id;gs.onchange=()=>{it.graph_id=Number(gs.value);plDirty=true};
      first=field('anim','GRAFO (NODI)',gs);
    }else if(t==='pause'){
      const pm=document.createElement('select');
      [['hold','Ultimo fotogramma fermo'],['blank','Schermo spento'],['release','Libera la board']].forEach(([v,x])=>{const o=document.createElement('option');o.value=v;o.textContent=x;pm.appendChild(o)});
      pm.value=it.pause_mode||'hold';pm.onchange=()=>{it.pause_mode=pm.value;plDirty=true};
      first=field('anim','PAUSA',pm);
    }else{
      const c=document.createElement('div');c.className='muted';c.style.padding='10px 0';
      c.textContent=plWidth()>=32?'🕒 Ora attuale HH:MM':'🕒 Ora attuale: ore e minuti si alternano';
      first=field('anim','OROLOGIO',c);
    }
    col.disabled=(t==='animation'||t==='graph')&&plIsColor()&&it.use_palette!==false;
    const en=document.createElement('input');en.type='checkbox';en.checked=it.enabled!==false;
    en.onchange=()=>{it.enabled=en.checked;plDirty=true;row.classList.toggle('off',!en.checked)};
    const parts=[field('pos','N°',pos),field('chk en','ATTIVO',en),first,field('num','DURATA (s)',dur)];
    parts.push(...makePlaylistFlagFields(it,plItems,()=>{plDirty=true},renderPlaylist,(l,el,c)=>field(c,l,el)));
    if(t!=='pause')parts.push(...makePlaylistTransitionFields(it,()=>{plDirty=true;renderPlTransitionBar()},(l,el,c)=>field(c,l,el)));
    if(t!=='pause'){
      const a=t==='animation'?animations.find(x=>Number(x.id)===it.animation_id):null;
      const aw=a?Number(a.width)||8:0, ah=a?Number(a.height)||8:0;
      const zoomOk=k=>k===1||(t==='animation'?(aw*k<=plWidth()&&ah*k<=plHeight()):(plWidth()>=8*k&&plHeight()>=8*k)); // solo se ci sta nella board
      it.scale=zoomValue(it.scale);
      while(!zoomOk(it.scale))it.scale/=2;
      const zsel=document.createElement('select');
      PL_ZOOMS.forEach(v=>{const o=document.createElement('option');o.value=v;o.textContent=v+'×';o.disabled=!zoomOk(v);zsel.appendChild(o)});
      zsel.value=String(it.scale);
      zsel.title=zoomOk(2)?'Ingrandisce ogni pixel (es. 2×: 8×8 → 16×16).':'Lo zoom 2× non sta nella board.';
      zsel.onchange=()=>{it.scale=Number(zsel.value);plDirty=true;renderPlaylist()};
      parts.push(field('num','ZOOM',zsel));
    }
    if(t==='graph'){
      const sp=document.createElement('input');sp.type='checkbox';sp.checked=!!it.subpixel;
      sp.disabled=!plIsColor();
      sp.title=plIsColor()?'Movimento fluido: quando un elemento si sposta di frazioni di pixel, i LED vicini si accendono a luminosità parziale invece di saltare di un pixel. Solo per i grafi e solo sulle board a colori.':'Sulle board monocromatiche i LED sono solo accesi o spenti: il movimento fluido non è disponibile.';
      sp.onchange=()=>{it.subpixel=sp.checked;plDirty=true;renderPlTransitionBar()};
      parts.push(field('chk','SUBPIXEL',sp));
    }
    if(t==='animation'&&!(Number(it.scale)>1)){
      const a=animations.find(x=>Number(x.id)===it.animation_id);
      const aw=a?Number(a.width):8, bw=plWidth();
      if(aw>0 && aw<bw){
        const maxR=Math.max(1,Math.floor(bw/aw));
        const rsel=document.createElement('select');
        for(let k=1;k<=maxR;k++){
          const o=document.createElement('option');o.value=k;o.textContent=k+'× ('+(k*aw)+'px)';rsel.appendChild(o);
        }
        const cur=Math.max(1,Math.min(maxR,Number(it.repeat_x)||maxR));
        it.repeat_x=cur;rsel.value=String(cur);
        rsel.onchange=()=>{it.repeat_x=Number(rsel.value);plDirty=true};
        parts.push(field('num','DUPLICA',rsel));
      }
    }
      if(t==='animation'||t==='text'||t==='graph'){
      const ff = field('num', t==='text'?'VELOCITÀ':'FPS', fps);
      if(t==='graph' && Number(it.fps) < 2){
        const warn = document.createElement('div');
        warn.className = 'muted';
        warn.style.cssText = 'color:#ffd21f;font-size:11px;margin-top:2px;';
        warn.textContent = '⚠ FPS basso: il grafo si muoverà a ' + it.fps + ' fps';
        ff.appendChild(warn);
      }
      parts.push(ff);
    }
    if(t!=='pause')parts.push(field('','COLORE',col),field('num','LUMIN. %',bri),field('chk','180°',rot));
    if((t==='animation'||t==='graph')&&plIsColor()){
      const up=document.createElement('input');up.type='checkbox';up.checked=it.use_palette!==false;
      up.onchange=()=>{it.use_palette=up.checked;plDirty=true;renderPlaylist()};
      parts.push(field('chk','PALETTE',up));
    }
    const acts=document.createElement('div');acts.className='f';
    const bx=document.createElement('div');bx.className='board-actions';
    const isSolo=plSoloSet.has(it);
    const soloBtn=iconBtn('Solo',()=>plSolo(it),isSolo?'In Solo: clicca per toglierla dal test':'Test momentaneo: manda in onda solo le righe in Solo (non salva niente)');soloBtn.className='solo'+(isSolo?' active':'');
    bx.append(soloBtn,iconBtn('↑',()=>moveItem(i,-1),'Su'),iconBtn('↓',()=>moveItem(i,1),'Giù'),iconBtn('✕',()=>{const gone=plItems.splice(i,1)[0];plDirty=true;if(plSoloSet.delete(gone)){if(plSoloOn())plSoloSend();else plSoloClear()}renderPlaylist()},'Rimuovi'));
    acts.appendChild(bx); parts.push(acts);
    row.append(...parts); box.appendChild(row);
  });
}
function moveTo(i,j){
  j=Math.max(0,Math.min(plItems.length-1,j));
  if(j===i){renderPlaylist();return}
  const [x]=plItems.splice(i,1);plItems.splice(j,0,x);
  plDirty=true;plFlash=j;renderPlaylist();
  setTimeout(()=>{plFlash=-1;document.querySelectorAll('#plItems .plrow.moved').forEach(r=>r.classList.remove('moved'))},1200);
}
function moveItem(i,d){const j=i+d;if(j<0||j>=plItems.length)return;moveTo(i,j)}
function addItem(type='animation'){
  if(type==='animation'&&!animations.length){$('plStatus').textContent='Non ci sono animazioni disponibili.';return}
  if(type==='graph'&&!graphs.length){$('plStatus').textContent='Non ci sono grafi: creane uno in ◈ Nodi.';return}
  const last=plItems[plItems.length-1];
  const it={type,enabled:true,transition_id:0,transition_out_id:0,animation_id:type==='animation'?Number(animations[0].id):0,graph_id:type==='graph'?graphs[0].id:0,text:'',duration:10,fps: (type === 'graph')
  ? Math.min(30, Math.max(1, Number($('ngFps').value) || 8))
  : (last?.type === 'clock' ? 8 : (last?.fps ?? 8)),color:last?.color??'#00ff66',brightness:last?.brightness??100,rotate:last?.rotate??(devices.find(d=>String(d.id)===plDid())?.rotate??false),use_palette:last?.use_palette??true,auto_duration:false,repeat_x:0,scale:1};
  if(type==='animation'){
    const a=animations.find(x=>Number(x.id)===it.animation_id);
    const aw=a?Number(a.width):8, bw=plWidth();
    if(aw>0 && aw<bw) it.repeat_x=Math.max(1,Math.floor(bw/aw));
  }
  if(type==='text'){it.text='';it.auto_duration=true;it.duration=5}
  if(type==='clock'){it.fps=1;it.duration=15}
  it.pause_mode='hold';
  plItems.push(it);plDirty=true;renderPlaylist();
}
async function savePlaylist(){
  plItems.forEach(it=>{if(!it.pause_mode)it.pause_mode='hold'});
  if(plItems.some(it=>itemType(it)==='text'&&!(it.text||'').trim())){$('plStatus').textContent='Un elemento di testo è vuoto.';return false}
  try{const soloKeep=plItems.map(x=>plSoloSet.has(x));plItems=await api(`/api/devices/${plDid()}/playlist${plSlotQ()}`,{method:'PUT',headers:JSONH,body:JSON.stringify({items:plItems})});
    if(soloKeep.length===plItems.length)plSoloSet=new Set(plItems.filter((_,k)=>soloKeep[k]));   // il server restituisce oggetti nuovi: si rimappa il Solo per posizione
    else plSoloClear();
    plDirty=false;renderPlaylist();$('plStatus').textContent=plSlotId?'Palinsesto della fascia salvato.':'Palinsesto salvato.';loadSlots();return true}
  catch(e){$('plStatus').textContent='Errore salvataggio: '+e.message;return false}
}
async function startPlaylist(){
  if(!plDid())return;
  if(plDirty&&!await savePlaylist())return;
  if(plSoloOn()){plSoloClear(false);renderPlaylist()}      // l'avvio normale chiude il test Solo (lato server)
  try{await api(`/api/devices/${plDid()}/playlist/start`,{method:'POST'});await loadSlots();const act=plSlots.find(x=>x.id===plActiveSlot);$('plStatus').textContent=(plSlotId===plActiveSlot)?'Palinsesto avviato.':`Avviato: in onda adesso ${act?`la fascia "${act.name}"`:'il palinsesto base'} (non quello che stai modificando).`;pollStatus()}
  catch(e){$('plStatus').textContent='Errore avvio: '+e.message}
}
async function stopPlaylist(){
  if(!plDid())return;
  if(plSoloOn()){plSoloClear(false);renderPlaylist()}
  try{await api(`/api/devices/${plDid()}/playlist/stop`,{method:'POST'});$('plStatus').textContent='Palinsesto fermato.';pollStatus()}
  catch(e){$('plStatus').textContent='Errore stop: '+e.message}
}
async function importPlaylist(mode){
  const src=$('plSource').value;
  if(!src){$('plStatus').textContent='Scegli la board di origine.';return}
  const name=devices.find(d=>String(d.id)===src)?.name||'';
  if(plDirty&&!confirm('Hai modifiche non salvate: verranno perse. Continuare?'))return;
  if(mode==='replace'&&plItems.length&&!confirm(`Sostituire il palinsesto con quello di "${name}"?`))return;
  try{plSoloClear();plItems=await api(`/api/devices/${plDid()}/playlist/import`,{method:'POST',headers:JSONH,body:JSON.stringify({source_id:Number(src),mode,slot_id:plSlotId})});plDirty=false;renderPlaylist();loadSlots();$('plStatus').textContent=mode==='replace'?`Copiato da "${name}".`:`Elementi aggiunti in coda.`}
  catch(e){$('plStatus').textContent='Errore: '+e.message}
}
// Riga con le statistiche di trasmissione (già nella lingua corrente: i numeri cambiano di continuo).
function streamText(s){
  const en=(window.getAppLanguage?.()||'it')==='en',L=(it,e)=>en?e:it;
  const num=v=>Number(v).toLocaleString(en?'en':'it');
  const pct=n=>{const t=s.sent+s.dropped+(s.rejected||0)+(s.timeouts||0);return t?` (${num(Math.round(n/t*1000)/10)}%)`:''};
  const out=[];let warn=false;
  out.push(s.ack_active?L('Con conferma','With confirmation'):L('Senza conferma','Without confirmation'));
  if(s.fps) out.push(`${s.fps_real==null?'…':num(s.fps_real)} ${L('di','of')} ${num(s.fps)} fps`);
  if(s.ack_active){
    out.push(`${L('confermati','confirmed')} ${num(s.acked||0)}`,`${L('saltati','skipped')} ${num(s.dropped)}${pct(s.dropped)}`);
    if(s.rejected){out.push(`${L('rifiutati','rejected')} ${num(s.rejected)}`);warn=true}
    if(s.timeouts){out.push(`${L('senza risposta','no reply')} ${num(s.timeouts)}`);warn=true}
    if(s.rtt_avg!=null) out.push(`${L('risposta','reply')} ${num(s.rtt_avg)} ms (95% ${L('entro','within')} ${num(s.rtt_p95)}, max ${num(s.rtt_max)})`);
    if(s.fps&&s.rtt_p95>1000/s.fps){out.push(`⚠ ${L('la board risponde più lentamente di un frame','the board replies slower than one frame')} (${Math.round(1000/s.fps)} ms)`);warn=true}
  }else{
    out.push(`${L('inviati','sent')} ${num(s.sent)} (${L('arrivo non verificato','arrival not verified')})`);
    if(s.ack){out.push(L('⚠ la board non sa confermare: serve ESPHome 2025.12 con supports_response','⚠ this board cannot confirm: it needs ESPHome 2025.12 with supports_response'));warn=true}
  }
  const m=Math.floor(s.seconds/60);out.push(`${L('da','for')} ${m?m+' min':s.seconds+' s'}`);
  return {text:out.join(' · '),warn};
}
// Pagina Statistiche: una riga per ogni board con un collegamento aperto.
function renderStreams(streams){
  const ul=$('st-stream-list');ul.replaceChildren();
  const name=id=>devices.find(d=>String(d.id)===id)?.name||`#${id}`;
  const rows=Object.entries(streams||{}).map(([id,s])=>[name(id),s]).sort((a,b)=>a[0].localeCompare(b[0]));
  for(const [board,s] of rows){
    const li=document.createElement('li'),b=document.createElement('b'),r=streamText(s);
    li.dataset.noTranslate='1';li.classList.toggle('warn',r.warn);
    b.textContent=board;li.append(b,' · '+r.text);ul.appendChild(li);
  }
  if(!rows.length){const li=document.createElement('li');li.textContent='Nessuna board in trasmissione.';ul.appendChild(li)}
}
async function pollStatus(){
  if($('playlistView').classList.contains('hidden')||!plDid())return;
  try{
    const all=await api('/api/playlists/status');
    const onAir={},running={},offline={};
    for(const[k,v]of Object.entries(all||{})){onAir[k]=!!(v&&(v.running||v.api_playlist||v.message?.showing));running[k]=!!(v&&v.running);offline[k]=!!(v&&v.offline)}
    if(JSON.stringify(onAir)!==JSON.stringify(plBoardOnAir)||JSON.stringify(running)!==JSON.stringify(plBoardRunning)||JSON.stringify(offline)!==JSON.stringify(plBoardOffline)){plBoardOnAir=onAir;plBoardRunning=running;plBoardOffline=offline;renderPlBoardButtons()}
    const st=all[plDid()],el=$('plRun');el.title='';
    const m=st&&st.message,showing=m&&m.showing,queued=m&&m.pending?` (+${m.pending} in coda)`:'';
    const msg=showing?` · ✉ messaggio in onda: "${showing}"${queued}`:'';
    if(st&&st.api_playlist){el.className='muted on';el.textContent=`● Palinsesto API: ${st.api_playlist.name||st.api_playlist.playlist_id} · priorità ${st.api_playlist.priority}`+(st.api_playlist.state==='resuming'?' · ripresa':'')}
    else if(st&&st.test){el.className='muted on test';el.textContent=`● Test Solo (non salvato): elemento ${(st.index??-1)+1}/${st.total}`+(st.error?` · ⚠ ${st.error}`:'')}
    else if(st&&st.running&&st.offline){
      // Board irraggiungibile: palinsesto sospeso, un tentativo al minuto (retry_at null = tentativo in corso)
      el.className='muted err';
      el.textContent=st.retry_at?`⚠ Board non raggiungibile: palinsesto sospeso, nuovo tentativo alle ${new Date(st.retry_at*1000).toLocaleTimeString(getAppLanguage()==='en'?'en-GB':'it-IT')}`:'⚠ Board non raggiungibile: nuovo tentativo in corso…';
      el.title=st.offline_detail||'';
    }
    else if(st&&st.running){el.className='muted on';el.textContent=`● In onda${st.slot?` (fascia "${st.slot}")`:''}: elemento ${(st.index??-1)+1}/${st.total}`+msg+(st.error?` · ⚠ ${st.error}`:'');if((st.slot_id||0)!==plActiveSlot)loadSlots()}
    else if(showing){el.className='muted on';el.textContent=`● Messaggio in onda: "${showing}"${queued}`}
    else{el.className='muted';el.textContent='Fermo'+(st&&st.error?` · ⚠ ${st.error}`:'')}
  }catch{}
}

/* PALINSESTI API */
let apiPlaylists=[],apiPlItems=[],apiPlBoards=[],apiPlDirty=false,apiPlCurrentId=null,apiPlPollTimer=null;
async function openApiPlaylistsView(){
  $('apiPlStatus').textContent='';
  await Promise.all([loadAnimations(),loadGraphs(),loadDevices($('device').value)]);
  await loadApiPlaylists();
  await pollApiPlaylistStatus();
  if(!apiPlPollTimer)apiPlPollTimer=setInterval(pollApiPlaylistStatus,3000);
}
async function loadApiPlaylists(keep=null){
  try{
    apiPlaylists=await api('/api/api-playlists');
    const sel=$('apiPlSelect');sel.replaceChildren();
    const blank=document.createElement('option');blank.value='';blank.textContent='Seleziona un palinsesto…';sel.appendChild(blank);
    apiPlaylists.forEach(p=>{const o=document.createElement('option');o.value=p.id;o.textContent=`${p.name} · priorità ${p.priority}`;o.dataset.noTranslate='1';sel.appendChild(o)});
    if(keep&&apiPlaylists.some(p=>p.id===keep))sel.value=keep;
    if(sel.value)selectApiPlaylist();else if(apiPlaylists.length) {sel.value=apiPlaylists[0].id;selectApiPlaylist()} else newApiPlaylist();
  }catch(e){$('apiPlStatus').textContent='Errore caricamento: '+e.message}
}
function selectApiPlaylist(){
  const p=apiPlaylists.find(x=>x.id===$('apiPlSelect').value);if(!p)return;
  apiPlCurrentId=p.id;$('apiPlId').value=p.id;$('apiPlId').disabled=true;
  $('apiPlName').value=p.name;$('apiPlPriority').value=p.priority;
  apiPlBoards=p.boards.slice();apiPlItems=p.items.map(x=>({...x}));apiPlDirty=false;
  renderApiPlBoards();renderApiPlItems();$('apiPlStatus').textContent='';
}
function newApiPlaylist(){
  apiPlCurrentId=null;$('apiPlSelect').value='';$('apiPlId').disabled=false;$('apiPlId').value='';$('apiPlName').value='';$('apiPlPriority').value=50;
  apiPlBoards=[];apiPlItems=[];apiPlDirty=false;renderApiPlBoards();renderApiPlItems();$('apiPlStatus').textContent='Nuovo palinsesto: scegli un ID stabile, le board e gli oggetti.';
}
function renderApiPlBoards(){
  const box=$('apiPlBoards');box.replaceChildren();
  if(!devices.length){box.textContent='Nessuna board configurata.';return}
  devices.forEach(d=>{
    const lab=document.createElement('label');lab.className='check';lab.style.cssText='display:flex;align-items:center;gap:8px;padding:8px;background:#101720;border-radius:5px';
    const cb=document.createElement('input');cb.type='checkbox';cb.checked=apiPlBoards.includes(Number(d.id));
    cb.onchange=()=>{apiPlBoards=cb.checked?[...apiPlBoards,Number(d.id)]:apiPlBoards.filter(x=>x!==Number(d.id));apiPlDirty=true};
    const txt=document.createElement('span');txt.textContent=`${d.name} · ${d.width}×${d.height}`;txt.dataset.noTranslate='1';
    lab.append(cb,txt);
    if(!d.has_key){const warn=document.createElement('span');warn.textContent='· chiave mancante';lab.appendChild(warn)}
    box.appendChild(lab);
  });
}
function apiPlField(label,el,cls=''){
  const w=document.createElement('div');w.className='f '+cls;const l=document.createElement('label');l.textContent=label;w.append(l,el);return w;
}
function renderApiPlItems(){
  const box=$('apiPlItems');box.replaceChildren();
  renderApiPlTransitionBar();
  if(!apiPlItems.length){const p=document.createElement('p');p.className='muted';p.textContent='Nessun oggetto. Aggiungi animazioni, grafi o altri elementi.';box.append(p);return}
  apiPlItems.forEach((it,i)=>{
    const row=document.createElement('div');row.className='plrow'+(it.enabled===false?' off':'');
    const type=document.createElement('select');[['animation','Animazione'],['graph','Grafo'],['text','Testo'],['clock','Orologio'],['pause','Pausa']].forEach(([v,t])=>{const o=document.createElement('option');o.value=v;o.textContent=t;type.append(o)});type.value=it.type||'animation';
    type.onchange=()=>{it.type=type.value;apiPlDirty=true;renderApiPlItems()};
    row.append(apiPlField('TIPO',type,'num'));
    row.append(...makePlaylistFlagFields(it,apiPlItems,()=>{apiPlDirty=true},renderApiPlItems,apiPlField));
    if(it.type!=='pause')row.append(...makePlaylistTransitionFields(it,()=>{apiPlDirty=true;renderApiPlTransitionBar()},apiPlField));
    if(it.type==='animation'||!it.type){
      const sel=document.createElement('select');animations.forEach(a=>{const o=document.createElement('option');o.value=a.id;o.textContent=a.name;sel.append(o)});
      if(!animations.some(a=>Number(a.id)===Number(it.animation_id))){const o=document.createElement('option');o.value=it.animation_id;o.textContent=`#${it.animation_id} (non trovata)`;sel.append(o)}
      sel.value=it.animation_id;sel.onchange=()=>{it.animation_id=Number(sel.value);apiPlDirty=true};row.append(apiPlField('ANIMAZIONE',sel,'anim'));
    }else if(it.type==='graph'){
      const sel=document.createElement('select');graphs.forEach(g=>{const o=document.createElement('option');o.value=g.id;o.textContent=g.name;sel.append(o)});
      if(!graphs.some(g=>Number(g.id)===Number(it.graph_id))){const o=document.createElement('option');o.value=it.graph_id;o.textContent=missingGraphLabel(it.graph_id);sel.append(o)}
      sel.value=it.graph_id;sel.onchange=()=>{it.graph_id=Number(sel.value);apiPlDirty=true};row.append(apiPlField('GRAFO',sel,'anim'));
      const sp=document.createElement('input');sp.type='checkbox';sp.checked=!!it.subpixel;sp.title='Movimento fluido: quando un elemento si sposta di frazioni di pixel, i LED vicini si accendono a luminosità parziale invece di saltare di un pixel. Solo per i grafi e solo sulle board a colori.';
      sp.onchange=()=>{it.subpixel=sp.checked;apiPlDirty=true;renderApiPlTransitionBar()};row.append(apiPlField('SUBPIXEL',sp,'chk'));
    }else if(it.type==='text'){
      const tx=document.createElement('input');tx.maxLength=120;tx.value=it.text||'';tx.placeholder='Testo da mostrare';tx.oninput=()=>{it.text=tx.value;apiPlDirty=true};row.append(apiPlField('TESTO',tx,'anim'));
    }else if(it.type==='pause'){
      const pm=document.createElement('select');[['hold','Mantieni'],['blank','Spegni'],['release','Libera']].forEach(([v,t])=>{const o=document.createElement('option');o.value=v;o.textContent=t;pm.append(o)});pm.value=it.pause_mode||'hold';pm.onchange=()=>{it.pause_mode=pm.value;apiPlDirty=true};row.append(apiPlField('MODALITÀ',pm,'anim'));
    }
    const duration=document.createElement('input');duration.type='number';duration.min=1;duration.max=86400;duration.value=it.duration??10;duration.onchange=()=>{it.duration=Math.max(1,Math.min(86400,Number(duration.value)||1));apiPlDirty=true};row.append(apiPlField('DURATA (s)',duration,'num'));
    if(['animation','graph','text'].includes(it.type)){
      const fps=document.createElement('input');fps.type='number';fps.min=1;fps.max=30;fps.value=it.fps||8;fps.onchange=()=>{it.fps=Math.max(1,Math.min(30,Number(fps.value)||8));apiPlDirty=true};row.append(apiPlField('FPS',fps,'num'));
    }
    if(it.type!=='pause'){
      const zoom=document.createElement('select');PL_ZOOMS.forEach(v=>{const o=document.createElement('option');o.value=v;o.textContent=v+'×';zoom.append(o)});zoom.value=String(zoomValue(it.scale));zoom.title='Ingrandisce ogni pixel (es. 2×: 8×8 → 16×16).';zoom.onchange=()=>{it.scale=Number(zoom.value);apiPlDirty=true};row.append(apiPlField('ZOOM',zoom,'num'));
      const color=document.createElement('input');color.type='color';color.value=it.color||'#00ff66';color.oninput=()=>{it.color=color.value;apiPlDirty=true};row.append(apiPlField('COLORE',color,'num'));
      const bri=document.createElement('input');bri.type='number';bri.min=1;bri.max=100;bri.value=it.brightness||100;bri.onchange=()=>{it.brightness=Math.max(1,Math.min(100,Number(bri.value)||100));apiPlDirty=true};row.append(apiPlField('LUMIN. %',bri,'num'));
      const pal=document.createElement('input');pal.type='checkbox';pal.checked=it.use_palette!==false;pal.onchange=()=>{it.use_palette=pal.checked;apiPlDirty=true};row.append(apiPlField('PALETTE',pal,'chk'));
    }
    const enabled=document.createElement('input');enabled.type='checkbox';enabled.checked=it.enabled!==false;enabled.onchange=()=>{it.enabled=enabled.checked;apiPlDirty=true;row.classList.toggle('off',!enabled.checked)};row.append(apiPlField('ATTIVO',enabled,'chk'));
    const actions=document.createElement('div');actions.className='board-actions';
    const up=document.createElement('button');up.type='button';up.textContent='↑';up.disabled=i===0;up.onclick=()=>{[apiPlItems[i-1],apiPlItems[i]]=[apiPlItems[i],apiPlItems[i-1]];apiPlDirty=true;renderApiPlItems()};
    const down=document.createElement('button');down.type='button';down.textContent='↓';down.disabled=i===apiPlItems.length-1;down.onclick=()=>{[apiPlItems[i+1],apiPlItems[i]]=[apiPlItems[i],apiPlItems[i+1]];apiPlDirty=true;renderApiPlItems()};
    const del=document.createElement('button');del.type='button';del.textContent='✕';del.onclick=()=>{apiPlItems.splice(i,1);apiPlDirty=true;renderApiPlItems()};actions.append(up,down,del);row.append(actions);box.append(row);
  });
}
function addApiPlItem(type){
  if(type==='animation'&&!animations.length){$('apiPlStatus').textContent='Non ci sono animazioni disponibili.';return}
  if(type==='graph'&&!graphs.length){$('apiPlStatus').textContent='Non ci sono grafi salvati.';return}
  apiPlItems.push({type,enabled:true,transition_id:0,transition_out_id:0,animation_id:type==='animation'?Number(animations[0].id):0,graph_id:type==='graph'?Number(graphs[0].id):0,text:'',duration:10,fps:8,color:'#00ff66',brightness:100,rotate:false,use_palette:true,pause_mode:'hold',auto_duration:false,repeat_x:0,scale:1});
  apiPlDirty=true;renderApiPlItems();
}
async function saveApiPlaylist(){
  const id=$('apiPlId').value.trim(),name=$('apiPlName').value.trim(),boards=apiPlBoards.slice();
  if(!/^[a-zA-Z0-9][a-zA-Z0-9_-]{1,63}$/.test(id)){$('apiPlStatus').textContent='ID non valido: usa 2–64 caratteri alfanumerici, - o _.';return}
  if(!name){$('apiPlStatus').textContent='Inserisci un nome.';return}
  if(!boards.length){$('apiPlStatus').textContent='Seleziona almeno una board.';return}
  if(!apiPlItems.length||!apiPlItems.some(x=>x.enabled!==false)){$('apiPlStatus').textContent='Aggiungi almeno un oggetto attivo.';return}
  const payload={id,name,priority:Math.max(0,Math.min(1000000,Number($('apiPlPriority').value)||0)),boards,items:apiPlItems};
  try{
    const url=apiPlCurrentId?`/api/api-playlists/${encodeURIComponent(apiPlCurrentId)}`:'/api/api-playlists';
    const saved=await api(url,{method:apiPlCurrentId?'PUT':'POST',headers:JSONH,body:JSON.stringify(payload)});
    apiPlCurrentId=saved.id;apiPlDirty=false;$('apiPlStatus').textContent='Palinsesto API salvato.';await loadApiPlaylists(saved.id);
  }catch(e){$('apiPlStatus').textContent='Errore salvataggio: '+e.message}
}
async function deleteApiPlaylist(){
  if(!apiPlCurrentId)return;
  if(!confirm(`Eliminare il palinsesto API "${apiPlCurrentId}"?`))return;
  try{await api(`/api/api-playlists/${encodeURIComponent(apiPlCurrentId)}`,{method:'DELETE'});apiPlCurrentId=null;await loadApiPlaylists();$('apiPlStatus').textContent='Palinsesto eliminato.'}
  catch(e){$('apiPlStatus').textContent='Errore eliminazione: '+e.message}
}
async function pollApiPlaylistStatus(){
  if($('apiPlaylistView').classList.contains('hidden'))return;
  try{
    const status=await api('/api/api-playlists/status');
    const lines=Object.entries(status).map(([id,s])=>`${devices.find(d=>String(d.id)===id)?.name||'Board '+id}: ${s.name} · priorità ${s.priority} · ${s.queued?.length||0} palinsesti in coda`);
    $('apiPlStatus').textContent=lines.length?'In esecuzione: '+lines.join(' | '):'Nessun palinsesto API in esecuzione.';
  }catch{}
}

let statsPollTimer = null;

/* FONT: scheda per creare e modificare i font a pixel dei nodi Testo e Ora.
   Un font: {id, name, height, spacing, glyphs:{carattere:[colonne]}, builtin}; nella colonna il bit r è la riga r. */
let fontsList=[], fontCur=null, fontDirty=false, fontSelChar=null, fontPaint=null;
const FONT_PUNCT={'’':"'",'‘':"'",'“':'"','”':'"','–':'-','—':'-','…':'...','\u00a0':' '};
// Colonne di un testo con un font (stessa logica di font_text_columns in core.py)
function fontTextCols(text,font){
  const g=font.glyphs||{},gap=Array(Number(font.spacing)||0).fill(0),cols=[];
  for(const ch of String(text).normalize('NFC')){
    for(const c of (ch in g?ch:(FONT_PUNCT[ch]||ch))){
      let cs=g[c];
      if(cs===undefined){
        const base=c.normalize('NFD')[0],sw=x=>x===x.toUpperCase()?x.toLowerCase():x.toUpperCase();
        for(const alt of [sw(c),base,sw(base),'?']) if(alt in g){cs=g[alt];break}
      }
      if(cs===undefined&&c===' ')cs=Array(Math.max(1,Math.floor(font.height/3))).fill(0);
      if(cs===undefined)continue;
      if(cols.length)cols.push(...gap);
      cols.push(...cs);
    }
  }
  return cols;
}
// Disegna colonne su un canvas: px = lato del pixel, i pixel spenti come punti scuri
function fontDrawCols(cv,cols,height,px,lit='#ff8a3d'){
  const w=Math.max(1,cols.length);cv.width=w*px;cv.height=height*px;
  const c=cv.getContext('2d');c.fillStyle='#0a0f15';c.fillRect(0,0,cv.width,cv.height);
  for(let x=0;x<w;x++)for(let r=0;r<height;r++){
    const on=((cols[x]||0)>>r)&1;c.fillStyle=on?lit:'#1a222d';
    c.fillRect(x*px+(px>3?1:0),r*px+(px>3?1:0),px-(px>3?1:0),px-(px>3?1:0));
  }
}
const fontLabel=f=>f.builtin?`${f.name} (${getAppLanguage()==='en'?'built-in':'di serie'})`:f.name;
async function loadFonts(){
  try{fontsList=(await api('/api/fonts')).fonts||[]}catch(e){fontsList=fontsList||[]}
  return fontsList;
}
// Opzioni del parametro Font nei nodi Testo e Ora
function fontOptions(n){
  const cur=String(n.params.font||'5x7');
  const opts=fontsList.map(f=>[String(f.id),fontLabel(f)]);
  if(!opts.length)opts.push(['5x7','5×7'],['3x5','3×5']);
  if(!opts.some(([v])=>v===cur))opts.push([cur,`${n.params.font_name||cur} (${getAppLanguage()==='en'?'missing: 5×7 is used':'mancante: si usa il 5×7'})`]);
  return opts;
}
// Font personalizzati usati da un grafo (nodi Testo e Ora): nomi, per l'avviso all'esportazione
function graphCustomFonts(graph){
  const names=new Set();
  ((graph&&graph.nodes)||[]).forEach(n=>{
    if(!n||(n.type!=='text'&&n.type!=='clock'))return;
    const f=String((n.params||{}).font||'5x7');
    if(f==='5x7'||f==='3x5')return;
    const font=fontsList.find(x=>String(x.id)===f);
    names.add(font?font.name:((n.params||{}).font_name||f));
  });
  return [...names];
}
function confirmCustomFontsExport(names,many){
  if(!names.length)return true;
  return confirm((many?'Alcuni grafi usano':'Il grafo usa')+` font personalizzati (${names.join(', ')}), che non vengono esportati.\nChi importa il file deve avere font con gli stessi nomi; altrimenti il testo verrà mostrato con il 5×7.\n\nEsportare comunque?`);
}
// Grafo importato: i font personalizzati si ritrovano per nome in questa installazione
function remapImportedFonts(graph){
  const missing=new Set();
  ((graph&&graph.nodes)||[]).forEach(n=>{
    if(!n||(n.type!=='text'&&n.type!=='clock'))return;
    const p=n.params||{},f=String(p.font||'5x7');
    if(f==='5x7'||f==='3x5')return;
    const byName=p.font_name?fontsList.find(x=>!x.builtin&&x.name.toLowerCase()===String(p.font_name).toLowerCase()):null;
    if(byName){p.font=String(byName.id);p.font_name=byName.name}
    else{missing.add(p.font_name||f);p.font='5x7';delete p.font_name}
  });
  return [...missing];
}

async function openFontsView(){
  await loadFonts();
  const keep=fontCur&&fontCur.id!=null?fontsList.find(f=>String(f.id)===String(fontCur.id)):null;
  if(!fontDirty)fontLoad(keep||fontsList.find(f=>!f.builtin)||fontsList[0]);
  else fontRender();
}
function fontLoad(f){
  fontCur=f?JSON.parse(JSON.stringify(f)):null;fontDirty=false;
  const chars=fontCur?fontSortedChars():[];
  fontSelChar=chars.find(c=>c!==' ')??chars[0]??null;
  fontRender();
}
function fontSortedChars(){return Object.keys(fontCur.glyphs).sort((a,b)=>a.codePointAt(0)-b.codePointAt(0))}
function fontSetDirty(){fontDirty=true;fontRenderSelect();fontRenderPreview()}
function fontRenderSelect(){
  const sel=$('fontSelect');sel.replaceChildren();
  fontsList.forEach(f=>{const o=document.createElement('option');o.value=String(f.id);o.textContent=fontLabel(f);o.dataset.noTranslate='1';sel.appendChild(o)});
  if(fontCur&&fontCur.id==null){const o=document.createElement('option');o.value='';o.textContent=`${fontCur.name} (${getAppLanguage()==='en'?'not saved':'non salvato'})`;o.dataset.noTranslate='1';sel.appendChild(o)}
  sel.value=fontCur?(fontCur.id==null?'':String(fontCur.id)):'';
  $('fontSave').textContent=fontDirty?'💾 Salva *':'💾 Salva';
}
function fontRender(){
  fontRenderSelect();
  const ro=!fontCur||!!fontCur.builtin;
  $('fontReadonly').classList.toggle('hidden',!fontCur||!fontCur.builtin);
  ['fontName','fontHeight','fontSpacing','fontAddChars','fontAddBtn','fontSave','fontDelete'].forEach(id=>$(id).disabled=ro);
  $('fontDup').disabled=!fontCur;
  if(fontCur){$('fontName').value=fontCur.name;$('fontHeight').value=fontCur.height;$('fontSpacing').value=fontCur.spacing}
  fontRenderGlyphs();fontRenderEditor();fontRenderPreview();
}
function fontRenderGlyphs(){
  const box=$('fontGlyphs');box.replaceChildren();
  if(!fontCur)return;
  const chars=fontSortedChars();
  if(!chars.length){const p=document.createElement('p');p.className='muted';p.textContent='Nessun carattere: scrivili qui sopra e premi Aggiungi.';box.appendChild(p);return}
  chars.forEach(ch=>{
    const b=document.createElement('button');b.type='button';b.className='font-glyph'+(ch===fontSelChar?' sel':'');
    b.title=`U+${ch.codePointAt(0).toString(16).toUpperCase().padStart(4,'0')}`;
    const cv=document.createElement('canvas');fontDrawCols(cv,fontCur.glyphs[ch],fontCur.height,Math.max(2,Math.min(4,Math.floor(40/Math.max(fontCur.height,1)))));
    const l=document.createElement('span');l.textContent=ch===' '?'␠':ch;l.dataset.noTranslate='1';
    b.append(cv,l);b.onclick=()=>{fontSelChar=ch;fontRenderGlyphs();fontRenderEditor()};
    box.appendChild(b);
  });
}
function fontRenderEditor(){
  const sec=$('fontEditorSection'),ch=fontSelChar;
  if(!fontCur||ch==null||!(ch in fontCur.glyphs)){sec.classList.add('hidden');return}
  sec.classList.remove('hidden');
  const ro=!!fontCur.builtin,cols=fontCur.glyphs[ch],h=fontCur.height;
  $('fontGlyphTitle').textContent=`${getAppLanguage()==='en'?'CHARACTER':'CARATTERE'} «${ch===' '?'␠':ch}» · ${cols.length}×${h}`;
  const grid=$('fontGrid');grid.replaceChildren();grid.classList.toggle('readonly',ro);
  grid.style.gridTemplateColumns=`repeat(${Math.max(cols.length,1)},22px)`;
  for(let r=0;r<h;r++)for(let x=0;x<cols.length;x++){
    const d=document.createElement('div');d.dataset.x=x;d.dataset.r=r;
    if((cols[x]>>r)&1)d.classList.add('on');grid.appendChild(d);
  }
  $('fontGlyphWidth').value=cols.length;
  ['fontGlyphWidth','fontGlyphClear','fontGlyphInvert','fontGlyphDelete'].forEach(id=>$(id).disabled=ro);
  document.querySelectorAll('#fontEditorSection [data-move]').forEach(b=>b.disabled=ro);
}
function fontRenderPreview(){
  const cv=$('fontPreview');
  if(!fontCur){cv.width=cv.height=1;return}
  const cols=fontTextCols($('fontPreviewText').value,fontCur);
  fontDrawCols(cv,[0,...cols,0],fontCur.height,cols.length>80?4:6);
}
function fontSetPixel(x,r,on){
  const cols=fontCur.glyphs[fontSelChar];if(!cols||x>=cols.length)return;
  const v=on?cols[x]|(1<<r):cols[x]&~(1<<r);if(v===cols[x])return;
  cols[x]=v;
  const cell=$('fontGrid').querySelector(`div[data-x="${x}"][data-r="${r}"]`);if(cell)cell.classList.toggle('on',on);
  fontSetDirty();
}
function fontGlyphChanged(){fontRenderGlyphs();fontRenderEditor();fontSetDirty()}
function fontChangeGlyph(fn){
  if(!fontCur||fontCur.builtin||fontSelChar==null)return;
  const mask=(1<<fontCur.height)-1;
  fontCur.glyphs[fontSelChar]=fn(fontCur.glyphs[fontSelChar],mask);fontGlyphChanged();
}
function fontAddChars(){
  if(!fontCur||fontCur.builtin)return;
  const added=[];
  for(const ch of $('fontAddChars').value.normalize('NFC')){
    if(ch in fontCur.glyphs||added.includes(ch)||/\p{C}/u.test(ch))continue;
    if(Object.keys(fontCur.glyphs).length>=512){setUserMsg('fontStatus','Massimo 512 caratteri per font.',true);break}
    fontCur.glyphs[ch]=Array(ch===' '?Math.max(1,Math.floor(fontCur.height/3)):Math.max(1,Math.round(fontCur.height*0.7))).fill(0);added.push(ch);
  }
  if(!added.length)return;
  $('fontAddChars').value='';fontSelChar=added[0];fontGlyphChanged();
}
function fontConfirmLeave(){return !fontDirty||confirm('Hai modifiche non salvate al font: verranno perse. Continuare?')}
function fontNew(){
  if(!fontConfirmLeave())return;
  fontCur={id:null,name:'Nuovo font',height:7,spacing:1,glyphs:{' ':[0,0]},builtin:false};fontSelChar=null;
  fontDirty=true;fontRender();$('fontName').focus();$('fontName').select();
}
function fontDuplicate(){
  if(!fontCur)return;
  const base=fontCur.builtin?`Font ${fontCur.name}`:fontCur.name;
  fontCur={...JSON.parse(JSON.stringify(fontCur)),id:null,builtin:false,name:`${base} (copia)`.slice(0,40)};
  fontDirty=true;fontRender();$('fontName').focus();$('fontName').select();
}
async function fontSave(){
  if(!fontCur||fontCur.builtin)return;
  const body={name:$('fontName').value.trim(),height:Number($('fontHeight').value),spacing:Number($('fontSpacing').value),glyphs:fontCur.glyphs};
  try{
    const saved=fontCur.id==null?await api('/api/fonts',{method:'POST',headers:JSONH,body:JSON.stringify(body)})
      :await api('/api/fonts/'+fontCur.id,{method:'PUT',headers:JSONH,body:JSON.stringify(body)});
    await loadFonts();const sel=fontSelChar;fontLoad(fontsList.find(f=>String(f.id)===String(saved.id))||saved);
    if(sel!=null&&sel in fontCur.glyphs){fontSelChar=sel;fontRenderGlyphs();fontRenderEditor()}
    setUserMsg('fontStatus','Font salvato. I grafi che lo usano si aggiornano da soli.');
  }catch(e){setUserMsg('fontStatus','Errore: '+e.message,true)}
}
async function fontDelete(){
  if(!fontCur||fontCur.builtin)return;
  if(fontCur.id==null){fontDirty=false;fontLoad(fontsList.find(f=>!f.builtin)||fontsList[0]);return}
  if(!confirm(`Eliminare il font "${fontCur.name}"?`))return;
  try{
    await api('/api/fonts/'+fontCur.id,{method:'DELETE'});await loadFonts();
    fontLoad(fontsList.find(f=>!f.builtin)||fontsList[0]);setUserMsg('fontStatus','Font eliminato.');
  }catch(e){setUserMsg('fontStatus','Errore: '+e.message,true)}
}
$('backFromFonts').onclick=()=>navigateTo('main');
$('fontSelect').onchange=e=>{
  const v=e.target.value;
  if(!fontConfirmLeave()){fontRenderSelect();return}
  fontLoad(fontsList.find(f=>String(f.id)===v));setUserMsg('fontStatus','');
};
$('fontNew').onclick=fontNew;
$('fontDup').onclick=fontDuplicate;
$('fontSave').onclick=fontSave;
$('fontDelete').onclick=fontDelete;
$('fontName').oninput=()=>{if(fontCur&&!fontCur.builtin){fontCur.name=$('fontName').value;fontSetDirty()}};
$('fontHeight').onchange=()=>{
  if(!fontCur||fontCur.builtin)return;
  const h=Math.max(1,Math.min(16,Math.round(Number($('fontHeight').value))||fontCur.height));$('fontHeight').value=h;
  if(h===fontCur.height)return;
  if(h<fontCur.height&&!confirm(`Abbassando l'altezza a ${h} pixel le righe sotto verranno tagliate. Continuare?`)){$('fontHeight').value=fontCur.height;return}
  const mask=(1<<h)-1;Object.keys(fontCur.glyphs).forEach(k=>{fontCur.glyphs[k]=fontCur.glyphs[k].map(c=>c&mask)});
  fontCur.height=h;fontGlyphChanged();
};
$('fontSpacing').onchange=()=>{
  if(!fontCur||fontCur.builtin)return;
  fontCur.spacing=Math.max(0,Math.min(4,Math.round(Number($('fontSpacing').value))||0));$('fontSpacing').value=fontCur.spacing;fontSetDirty();
};
$('fontImportOpen').onclick=()=>{$('fontImportPanel').classList.toggle('hidden')};
$('fontImportCancel').onclick=()=>$('fontImportPanel').classList.add('hidden');
$('fontImportPanel').addEventListener('submit',e=>e.preventDefault());
$('fontImportRun').onclick=async()=>{
  const file=$('fontImportFile').files[0];
  if(!file){setUserMsg('fontStatus','Scegli prima un file .ttf o .otf.',true);return}
  if(!fontConfirmLeave())return;
  const fd=new FormData();fd.append('file',file);
  fd.append('height',String(Math.round(Number($('fontImportHeight').value))||8));
  fd.append('size',String(Math.round(Number($('fontImportSize').value))||0));
  fd.append('chars',$('fontImportChars').value);
  const btn=$('fontImportRun');btn.disabled=true;setUserMsg('fontStatus','Importazione in corso…');
  try{
    const r=await api('/api/fonts/import-ttf',{method:'POST',body:fd});
    fontCur={id:null,name:r.name,height:r.height,spacing:r.spacing,glyphs:r.glyphs,builtin:false};
    const chars=fontSortedChars();fontSelChar=chars.find(c=>/[A-Za-z]/.test(c))??chars[0]??null;
    fontDirty=true;fontRender();$('fontImportPanel').classList.add('hidden');
    const en=getAppLanguage()==='en',L=(it,e)=>en?e:it,list=a=>a.length>24?a.slice(0,24).join('')+'…':a.join('');
    setUserMsg('fontStatus',L(`Importati ${chars.length} caratteri alla dimensione ${r.size}. Controlla il risultato e premi Salva.`,`Imported ${chars.length} characters at size ${r.size}. Check the result and press Save.`)
      +(r.missing.length?L(` Mancano nel file: ${list(r.missing)}.`,` Missing from the file: ${list(r.missing)}.`):'')
      +(r.clipped.length?L(` Tagliati in alto o in basso: ${list(r.clipped)}.`,` Cut at the top or bottom: ${list(r.clipped)}.`):'')
      +(r.cut.length?L(` Troppo larghi, tagliati a 32 colonne: ${list(r.cut)}.`,` Too wide, cut to 32 columns: ${list(r.cut)}.`):''));
  }catch(e){setUserMsg('fontStatus','Errore: '+e.message,true)}
  finally{btn.disabled=false}
};
$('fontAddBtn').onclick=fontAddChars;
$('fontAddChars').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();fontAddChars()}};
$('fontPreviewText').oninput=fontRenderPreview;
$('fontGlyphWidth').onchange=()=>fontChangeGlyph(cols=>{
  const w=Math.max(0,Math.min(32,Math.round(Number($('fontGlyphWidth').value))||0));
  return w<=cols.length?cols.slice(0,w):cols.concat(Array(w-cols.length).fill(0));
});
document.querySelectorAll('#fontEditorSection [data-move]').forEach(b=>b.onclick=()=>fontChangeGlyph((cols,mask)=>({
  left:()=>cols.slice(1).concat(cols.length?[0]:[]),
  right:()=>cols.length?[0].concat(cols.slice(0,-1)):cols,
  up:()=>cols.map(c=>c>>1),
  down:()=>cols.map(c=>(c<<1)&mask),
})[b.dataset.move]()));
$('fontGlyphClear').onclick=()=>fontChangeGlyph(cols=>cols.map(()=>0));
$('fontGlyphInvert').onclick=()=>fontChangeGlyph((cols,mask)=>cols.map(c=>~c&mask));
$('fontGlyphDelete').onclick=()=>{
  if(!fontCur||fontCur.builtin||fontSelChar==null)return;
  delete fontCur.glyphs[fontSelChar];
  const chars=fontSortedChars();fontSelChar=chars.find(c=>c!==' ')??chars[0]??null;fontGlyphChanged();
};
// Disegno a mano libera: il primo pixel decide se si accende o si spegne per tutto il trascinamento
function fontCellAt(e){const el=document.elementFromPoint(e.clientX,e.clientY);return el&&el.parentElement===$('fontGrid')&&el.dataset.x!=null?el:null}
$('fontGrid').addEventListener('pointerdown',e=>{
  if(!fontCur||fontCur.builtin)return;
  const cell=fontCellAt(e);if(!cell)return;
  e.preventDefault();fontPaint=!cell.classList.contains('on');
  fontSetPixel(Number(cell.dataset.x),Number(cell.dataset.r),fontPaint);
});
$('fontGrid').addEventListener('pointermove',e=>{
  if(fontPaint===null)return;
  const cell=fontCellAt(e);if(cell)fontSetPixel(Number(cell.dataset.x),Number(cell.dataset.r),fontPaint);
});
window.addEventListener('pointerup',()=>{if(fontPaint!==null){fontPaint=null;fontRenderGlyphs()}});
window.addEventListener('pointercancel',()=>{fontPaint=null});
document.addEventListener('pixelanim:languagechange',()=>{if(!$('fontsView').classList.contains('hidden'))fontRender()});

function updateNav(name){
  $('nav').classList.remove('hidden');
  $('openPlaylist').disabled = name==='playlist';
  $('openApiPlaylists').disabled = name==='api-playlists';
  $('openNodes').disabled    = name==='nodes';
  $('openFonts').disabled    = name==='fonts';
  $('openSettings').disabled = name==='settings';
  $('openMonitor').disabled  = name==='monitor';
  $('openStats').disabled    = name==='stats';
  $('openPlaylist').classList.toggle('active', name==='playlist');
  $('openApiPlaylists').classList.toggle('active', name==='api-playlists');
  $('openNodes').classList.toggle('active', name==='nodes');
  $('openFonts').classList.toggle('active', name==='fonts');
  $('openSettings').classList.toggle('active', name==='settings');
  $('openMonitor').classList.toggle('active', name==='monitor');
  $('openStats').classList.toggle('active', name==='stats');
}

function showView(name){
  $('mainView').classList.toggle('hidden',name!=='main');
  $('settingsView').classList.toggle('hidden',name!=='settings');
  $('playlistView').classList.toggle('hidden',name!=='playlist');
  $('apiPlaylistView').classList.toggle('hidden',name!=='api-playlists');
  $('nodesView').classList.toggle('hidden',name!=='nodes');
  $('fontsView').classList.toggle('hidden',name!=='fonts');
  $('monitorView').classList.toggle('hidden',name!=='monitor');
  $('statsView').classList.toggle('hidden',name!=='stats');
  document.body.classList.toggle('nodes-active', name==='nodes');
  $('ngPreviewPanel').classList.toggle('hidden', name!=='nodes');
  updateNav(name);
  if(name==='settings'){closeForm();openUsersSection().then(openCredSection).then(openBackupSection);$('settingsStatus').textContent='';$('paletteStatus').textContent='';renderBoards();loadPalette();renderMsgDoc();loadMessageQueue()}
  if(name==='playlist')openPlaylistView();
  if(name==='api-playlists')openApiPlaylistsView();
  if(name==='nodes')openNodesView();
  if(name==='fonts')openFontsView();
  if(name==='monitor')openMonitorView();
  if(name!=='monitor') stopMonitorPolling();
  if(name==='stats'){
    loadDashboardStats();
    if(!statsPollTimer) statsPollTimer = setInterval(loadDashboardStats, 5000);
  } else if(statsPollTimer){
    clearInterval(statsPollTimer);
    statsPollTimer = null;
  }
}
function switchTab(tabId) {
  // Nascondi tutte le tab (adatta in base a come gestisci i tab nel tuo index.html)
  document.querySelectorAll('.tab-pane').forEach(el => el.style.display = 'none');
  
  const target = $(`section-${tabId}`);
  if (target) target.style.display = 'block';

  if (tabId === 'stats') {
    loadDashboardStats();
    if (!statsPollTimer) statsPollTimer = setInterval(loadDashboardStats, 5000); // Aggiorna ogni 5s
  } else {
    if (statsPollTimer) { clearInterval(statsPollTimer); statsPollTimer = null; }
  }
}

$('clearStatsErrors').onclick = async () => {
  try {
    await api('/api/stats/errors/clear', { method: 'POST' });
    await loadDashboardStats();
  } catch (e) {
    $('st-errors').textContent = 'Errore svuotando gli errori: ' + e.message;
  }
};

$('openStats').onclick = () => navigateTo('stats');
$('backFromStats').onclick = () => navigateTo('main');
$('refreshStats').onclick = () => loadDashboardStats();

async function loadDashboardStats() {
  const errBox = document.getElementById('st-errors');
  try {
    const data = (typeof api === 'function')
      ? await api('/api/stats')
      : await (await fetch('/api/stats')).json();

    if (!data || !data.render) {
      throw new Error('Risposta /api/stats non valida o vuota');
    }

    const setText = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.textContent = val;
    };

    const uptimeSec = Number(data.uptime_sec || 0);
    setText('st-uptime', `${Math.floor(uptimeSec / 60)} min (${uptimeSec}s)`);

    const cacheHitRate = data.cache?.hit_rate;
    const hitRatio = cacheHitRate !== null && cacheHitRate !== undefined
      ? `${(cacheHitRate * 100).toFixed(1)}%`
      : 'N/A';
    setText('st-hitrate', hitRatio);
    setText('st-rendertotal', String(data.render.total ?? 0));

    const avg = data.render.duration_sec && data.render.duration_sec.avg !== null
      ? `${data.render.duration_sec.avg}s`
      : 'N/A';
    setText('st-avgdur', avg);

    const cacheUl = document.getElementById('st-cache-list');
    if (cacheUl && data.cache) {
      cacheUl.replaceChildren();
      const cs = data.cache.stats || {};
      const cacheRate = data.cache.hit_rate == null ? 'N/D' : `${(data.cache.hit_rate * 100).toFixed(1)}%`;
      [
        `Stato: ${data.cache.disabled ? 'Disattivata' : 'Attiva'}`,
        `Hit rate: ${cacheRate}`,
        `HIT: ${cs.hits ?? data.render.hit ?? 0} · MISS: ${cs.misses ?? data.render.miss ?? 0} · BYPASS: ${cs.bypass ?? data.render.bypass ?? 0}`,
        `Voci in RAM: ${data.cache.entries} / ${data.cache.max_entries}`,
        `Frame in RAM: ${data.cache.frames} / ${data.cache.max_frames}`,
        `Scadute: ${cs.expired ?? 0} · Espulse per limite: ${cs.evictions ?? 0}`,
        `Inserimenti: ${cs.puts ?? 0} · Invalidazioni: ${cs.invalidations ?? 0}`,
        ...(data.cache.disk ? [
          `Render su disco: ${data.cache.disk.files} · Letture da disco: ${data.cache.disk.stats?.hits ?? 0}`,
          `Spazio su disco: ${(data.cache.disk.bytes / 1048576).toFixed(1)} / ${Math.round(data.cache.disk.max_bytes / 1048576)} MB`,
          `Pre-render in background: ${data.cache.disk.stats?.prewarm ?? 0} · Tempo di pre-render: ${(data.cache.disk.stats?.prewarm_sec ?? 0).toFixed(1)} s`
        ] : [])
      ].forEach(text => {
        const li = document.createElement('li');
        li.textContent = text;
        cacheUl.appendChild(li);
      });
    }

    const paletteUl = document.getElementById('st-palette-cache-list');
    if (paletteUl && data.palette_cache) {
      paletteUl.replaceChildren();
      const pc = data.palette_cache;
      const ps = pc.stats || {};
      const paletteRate = pc.hit_rate == null ? 'N/D' : `${(pc.hit_rate * 100).toFixed(1)}%`;
      [
        `Stato: ${pc.loaded ? 'Caricata in RAM' : 'Non caricata'}`,
        `Hit rate: ${paletteRate} · TTL: ${pc.ttl_sec}s`,
        `HIT: ${ps.hits ?? 0} · MISS: ${ps.misses ?? 0}`,
        `Scadute: ${ps.expired ?? 0} · Letture da DB: ${ps.loads ?? 0}`,
        `Invalidazioni: ${ps.invalidations ?? 0}`,
        `Età voce corrente: ${pc.age_sec == null ? 'N/D' : `${pc.age_sec}s`}`
      ].forEach(text => {
        const li = document.createElement('li');
        li.textContent = text;
        paletteUl.appendChild(li);
      });
    }

    const animCacheUl = document.getElementById('st-anim-cache-list');
    if (animCacheUl) {
      animCacheUl.replaceChildren();
      const ac = data.anim_cache || { entries: 0, ids: [] };
      const li = document.createElement('li');
      li.textContent = `Animazioni in cache RAM: ${ac.entries} (ID: ${(ac.ids || []).join(', ') || 'Nessuna'})`;
      animCacheUl.appendChild(li);
    }

    const playUl = document.getElementById('st-play-list');
    if (playUl && data.play_item) {
      playUl.replaceChildren();
      const kinds = Object.entries(data.play_item.by_kind || {})
        .map(([k, v]) => `${k}: ${v}`).join(', ') || 'Nessuno';
      [
        `Riproduzioni Totali (Play): ${data.play_item.total ?? 0}`,
        `Tipi di Contenuto: ${kinds}`
      ].forEach(text => {
        const li = document.createElement('li');
        li.textContent = text;
        playUl.appendChild(li);
      });
    }

    renderStreams(data.streams);

    if (errBox) {
      errBox.replaceChildren();
      const errs = data.recent_errors || [];
      if (errs.length > 0) {
        errs.forEach(err => {
          const div = document.createElement('div');
          div.textContent = `[${err.ts}] ${err.msg}`;
          errBox.appendChild(div);
        });
      } else {
        errBox.textContent = 'Nessun errore recente registrato.';
      }
    }
  } catch (e) {
    console.error('Errore nel recupero delle statistiche:', e);
    if (errBox) {
      errBox.textContent = `Errore caricamento statistiche: ${e.message || e}`;
    }
  }
}

let plPrev='';

/* WIRING */
$('device').addEventListener('change',syncMainBoardRotation);
$('openPlaylist').onclick=()=>navigateTo('playlist');
$('openApiPlaylists').onclick=()=>navigateTo('api-playlists');
$('backFromApiPlaylists').onclick=()=>navigateTo('main');
$('apiPlSelect').onchange=()=>{if(apiPlDirty&&!confirm('Hai modifiche non salvate: perderle?')){$('apiPlSelect').value=apiPlCurrentId||'';return}selectApiPlaylist()};
$('apiPlNew').onclick=()=>{if(apiPlDirty&&!confirm('Hai modifiche non salvate: perderle?'))return;newApiPlaylist()};
$('apiPlDelete').onclick=deleteApiPlaylist;
$('apiPlSave').onclick=saveApiPlaylist;
$('apiPlAddAnimation').onclick=()=>addApiPlItem('animation');
$('apiPlAddGraph').onclick=()=>addApiPlItem('graph');
$('apiPlAddText').onclick=()=>addApiPlItem('text');
$('apiPlAddClock').onclick=()=>addApiPlItem('clock');
$('apiPlAddPause').onclick=()=>addApiPlItem('pause');
$('apiPlName').oninput=()=>apiPlDirty=true;
$('apiPlPriority').oninput=()=>apiPlDirty=true;
$('apiPlId').oninput=()=>apiPlDirty=true;
$('backFromPlaylist').onclick=()=>navigateTo('main');
$('openNodes').onclick=()=>navigateTo('nodes');
$('openFonts').onclick=()=>navigateTo('fonts');
$('backFromNodes').onclick=()=>navigateTo('main');
$('openMonitor').onclick=()=>navigateTo('monitor');
$('backFromMonitor').onclick=()=>navigateTo('main');
$('openSettings').onclick=()=>navigateTo('settings');
$('backMain').onclick=()=>navigateTo('main');

$('ngSelect').onchange=selectGraph;
/* Pannello anteprima ridimensionabile (bordo sinistro) e riducibile a striscia; larghezza e stato restano tra le visite. */
const NG_PV_W_KEY='pixelanim.ngPreviewWidth', NG_PV_COLLAPSED_KEY='pixelanim.ngPreviewCollapsed', NG_PV_DEFAULT=280;
function setPreviewWidth(w,save=true){
  w=Math.round(Math.max(200,Math.min(800,window.innerWidth*0.6,w)));
  document.documentElement.style.setProperty('--ng-pv-w',w+'px');
  if(save) localStorage.setItem(NG_PV_W_KEY,String(w));
}
function setPreviewCollapsed(on){
  document.body.classList.toggle('ng-pv-collapsed',on);
  $('ngPvToggle').textContent=on?'«':'»';
  localStorage.setItem(NG_PV_COLLAPSED_KEY,on?'1':'0');
}
setPreviewWidth(Number(localStorage.getItem(NG_PV_W_KEY))||NG_PV_DEFAULT,false);
setPreviewCollapsed(localStorage.getItem(NG_PV_COLLAPSED_KEY)==='1');
$('ngPvToggle').onclick=()=>setPreviewCollapsed(!document.body.classList.contains('ng-pv-collapsed'));
{
  const handle=document.querySelector('#ngPreviewPanel .ng-pv-resize');
  handle.addEventListener('dblclick',()=>setPreviewWidth(NG_PV_DEFAULT));
  handle.addEventListener('pointerdown',e=>{
    if(e.button!==0)return;
    e.preventDefault();
    const sx=e.clientX, sw=$('ngPreviewPanel').getBoundingClientRect().width;
    handle.classList.add('dragging');
    const move=ev=>setPreviewWidth(sw+(sx-ev.clientX));   // il pannello sta a destra: trascinando a sinistra si allarga
    const up=()=>{
      handle.classList.remove('dragging');
      document.removeEventListener('pointermove',move);
      document.removeEventListener('pointerup',up);
      document.removeEventListener('pointercancel',up);
    };
    document.addEventListener('pointermove',move);
    document.addEventListener('pointerup',up);
    document.addEventListener('pointercancel',up);
  });
}
document.addEventListener('keydown',e=>{
  if($('nodesView').classList.contains('hidden')||!ng.graph||algoEditId)return;
  if(document.querySelector('.bm-focus-mode,.bm-import-modal'))return;
  const mod=e.ctrlKey||e.metaKey, key=e.key.toLowerCase();
  if(mod&&key==='s'){ e.preventDefault(); saveGraph(); return; }        // Ctrl+S salva anche mentre si scrive in un campo
  const tg=e.target;
  if(tg instanceof Element && (tg.closest('input,textarea,select,[contenteditable="true"],.bm-editor,.ng-pick-pop')))return;
  if(mod&&(key==='z'||key==='y')){
    if(document.querySelector('.bm-editor:hover'))return;   // sopra l'editor pixel art vale il suo annulla
    e.preventDefault(); if(key==='y'||e.shiftKey)ngRedo(); else ngUndo(); return;
  }
  if(mod&&key==='a'){ e.preventDefault(); setSelection([...ng.graph.nodes.map(n=>n.id),'out']); }
  else if(mod&&key==='d'&&ngSel.size){ e.preventDefault(); duplicateSelected(); }
  else if((e.key==='Delete'||e.key==='Backspace')&&ngSel.size){ e.preventDefault(); deleteSelected(); }
  else if(e.key==='Escape'&&!$('ngHelp').classList.contains('hidden')){ setNgHelp(false); }
  else if(e.key==='Escape'&&ngSel.size){ setSelection([]); }
});
$('ngName').oninput=()=>{ng.dirty=true;$('ngDirty').textContent='● modifiche non salvate'};
$('ngSave').onclick=()=>saveGraph(false);
$('ngDup').onclick=()=>{$('ngName').value=($('ngName').value.trim()||'Grafo')+' (copia)';saveGraph(true)};
$('ngDel').onclick=deleteGraph;
$('ngResetView').onclick=fitView;
// Incolla un JSON di grafo (o di backup) direttamente nella finestra dei nodi
document.addEventListener('paste',e=>{
  if($('nodesView').classList.contains('hidden')||algoEditId)return;
  const tg=e.target;
  if(tg instanceof Element&&tg.closest('input,textarea,select,[contenteditable="true"],.bm-editor,.ng-pick-pop'))return;
  const text=(e.clipboardData&&e.clipboardData.getData('text'))||'';
  if(!/^\s*\{/.test(text))return;
  e.preventDefault();
  if(text.length>5_000_000){ngStatus('Testo incollato troppo grande.');return}
  let data;
  try{data=JSON.parse(text)}catch{ngStatus('Il testo incollato non è un JSON valido.');return}
  importGraphData(data,'Grafo incollato');
});
// Guida dell'editor: pannello sopra l'area dei nodi, aperto solo su richiesta
function setNgHelp(open){
  $('ngHelp').classList.toggle('hidden',!open);
  $('ngHelpBtn').classList.toggle('active',open);
  $('ngHelpBtn').setAttribute('aria-expanded',open?'true':'false');
}
$('ngHelpBtn').onclick=()=>setNgHelp($('ngHelp').classList.contains('hidden'));
$('ngHelpClose').onclick=()=>setNgHelp(false);
$('ngExport').onclick=exportGraph;
$('ngExportAll').onclick=exportAllGraphs;
$('ngExportGif').onclick=exportGraphGif;
$('ngImport').onclick=()=>$('ngImportFile').click();
$('ngImportFile').onchange=async e=>{const f=e.target.files[0];e.target.value='';await importFile(f)};
document.querySelectorAll('.ngadd').forEach(b=>{
  const label=document.createElement('span');
  label.className='ng-node-label';
  label.textContent=b.textContent.trim();
  b.textContent='';
  b.appendChild(label);
  // I nodi che elaborano o trasformano ricevono anche un ingresso.
  if(['line','rect','circle','polygon','arc','gauge','gradient','bitmap','text','clock','subgraph','animation','algo','repeat','combine','color','move','rotate','scale','mirror','blink','trail','viewport','width','mix','if','for'].includes(b.dataset.type)) b.classList.add('ng-has-input');
  b.onclick=()=>addNode(b.dataset.type);
  b.addEventListener('dragstart',e=>{
    e.dataTransfer.effectAllowed='copy';
    e.dataTransfer.setData('application/x-pixelanim-node',b.dataset.type);
    e.dataTransfer.setData('text/plain',b.dataset.type);
  });
});
const paletteFilter=$('ngPaletteFilter');
if(paletteFilter) paletteFilter.addEventListener('input',()=>{
  const q=paletteFilter.value.trim().toLocaleLowerCase();
  document.querySelectorAll('#ngPalette .ng-palette-group').forEach(group=>{
    let visible=0;
    group.querySelectorAll('.ngadd').forEach(btn=>{
      const match=!q||btn.textContent.toLocaleLowerCase().includes(q)||btn.dataset.type.toLocaleLowerCase().includes(q)||(btn.title||'').toLocaleLowerCase().includes(q);
      btn.classList.toggle('filtered-out',!match);
      if(match)visible++;
    });
    group.hidden=visible===0;
    if(q&&visible)group.open=true;
  });
  if(!q)document.querySelectorAll('#ngPalette .ng-palette-group').forEach(group=>group.hidden=false);
});
$('ngWrap').addEventListener('dragover',e=>{
  if(e.dataTransfer.types.includes('application/x-pixelanim-node')||e.dataTransfer.types.includes('text/plain')){
    e.preventDefault();e.dataTransfer.dropEffect='copy';$('ngWrap').classList.add('drag-over');
  }
});
$('ngWrap').addEventListener('dragleave',e=>{
  if(!e.relatedTarget||!$('ngWrap').contains(e.relatedTarget))$('ngWrap').classList.remove('drag-over');
});
$('ngWrap').addEventListener('drop',e=>{
  e.preventDefault();$('ngWrap').classList.remove('drag-over');
  const type=e.dataTransfer.getData('application/x-pixelanim-node')||e.dataTransfer.getData('text/plain');
  if(!NG_TYPES[type])return;
  const r=$('ngWrap').getBoundingClientRect();
  const x=Math.max(-NG_OX,Math.min(NG_CW-240,Math.round((e.clientX-r.left-ngTx)/ngScale)));
  const y=Math.max(-NG_OY,Math.min(NG_CH-220,Math.round((e.clientY-r.top-ngTy)/ngScale)));
  addNode(type,x,y);
});
document.querySelectorAll('.ngitem').forEach(b=>b.addEventListener('click',()=>{const d=b.closest('details');if(d)d.open=false}));
document.addEventListener('click',e=>{document.querySelectorAll('.ngadd-menu[open]').forEach(d=>{if(!d.contains(e.target))d.open=false})});
$('ngSize').onchange=schedulePreview;
$('ngFps').onchange=schedulePreview;
$('ngBoard').onchange=()=>{
  const d=devices.find(x=>String(x.id)===$('ngBoard').value);
  if(d&&[...$('ngSize').options].some(o=>o.value===`${d.width}x${d.height}`)){ $('ngSize').value=`${d.width}x${d.height}`;schedulePreview(); }
};
$('ngPlay').onclick=playOnBoard;
$('ngStop').onclick=stopOnBoard;

$('deviceIconUpload').onclick=()=>$('deviceIconFile').click();
$('deviceIconFile').onchange=async()=>{
  const f=$('deviceIconFile').files[0];$('deviceIconFile').value='';if(!f)return;
  try{formIcon=await loadIconFile(f);renderIconPicker()}
  catch(e){$('settingsStatus').textContent='Errore immagine: '+e.message}
};
$('plSlot').onchange=async()=>{
  if(plDirty&&!confirm('Hai modifiche non salvate: verranno perse. Continuare?')){$('plSlot').value=String(plSlotId);return}
  await selectSlot(Number($('plSlot').value));
};
$('plSlotNew').onclick=newSlot;$('plSlotSave').onclick=saveSlot;$('plSlotDel').onclick=deleteSlot;
$('plSlotUp').onclick=()=>moveSlot(-1);$('plSlotDown').onclick=()=>moveSlot(1);
$('plAutostart').onchange=async()=>{
  const d=devices.find(x=>String(x.id)===plDid());if(!d)return;
  const on=$('plAutostart').checked;
  try{await api(`/api/devices/${d.id}/autostart`,{method:'PUT',headers:JSONH,body:JSON.stringify({enabled:on})});d.autostart=on;$('plStatus').textContent=on?'Autostart attivato.':'Autostart disattivato.'}
  catch(e){$('plAutostart').checked=!on;$('plStatus').textContent='Errore: '+e.message}
};
// ── Pausa periodica ──
let plPauseTimer=null;
async function loadPlPause(){
  const box=$('plPauseBox');if(!box)return;
  const did=plDid();
  const set=c=>{$('plPauseOn').checked=!!c.enabled;$('plPauseEvery').value=c.every;$('plPauseDur').value=c.duration;$('plPauseTol').value=c.tolerance;$('plPauseMode').value=c.mode;plPauseEnable(!!did)};
  if(!did){set({enabled:false,every:600,duration:30,tolerance:30,mode:'blank'});plPauseEnable(false);return}
  try{set(await api(`/api/devices/${did}/playlist/pause`))}catch(e){$('plStatus').textContent='Errore pausa periodica: '+e.message}
}
function plPauseEnable(on){['plPauseOn','plPauseEvery','plPauseDur','plPauseTol','plPauseMode'].forEach(id=>{$(id).disabled=!on});}
function plPauseSave(){
  clearTimeout(plPauseTimer);
  plPauseTimer=setTimeout(async()=>{
    const did=plDid();if(!did)return;
    const num=(id,lo,hi,def)=>{const v=parseInt($(id).value,10);return Number.isFinite(v)?Math.max(lo,Math.min(hi,v)):def};
    const every=num('plPauseEvery',5,86400,600);
    const body={enabled:$('plPauseOn').checked,every,duration:num('plPauseDur',1,3600,30),tolerance:Math.min(num('plPauseTol',0,86400,30),every),mode:$('plPauseMode').value};
    try{
      const c=await api(`/api/devices/${did}/playlist/pause`,{method:'PUT',headers:JSONH,body:JSON.stringify(body)});
      $('plPauseEvery').value=c.every;$('plPauseDur').value=c.duration;$('plPauseTol').value=c.tolerance;
      $('plStatus').textContent=c.enabled?`Pausa periodica: ${c.duration}s ogni ${c.every}s (±${c.tolerance}s).`:'Pausa periodica disattivata.';
    }catch(e){$('plStatus').textContent='Errore pausa periodica: '+e.message}
  },400);
}
['plPauseOn','plPauseEvery','plPauseDur','plPauseTol','plPauseMode'].forEach(id=>{const el=$(id);if(el)el.addEventListener('change',plPauseSave)});
$('plShuffle').onchange=async()=>{
  const d=devices.find(x=>String(x.id)===plDid());if(!d)return;
  const on=$('plShuffle').checked;
  try{
    await api(`/api/devices/${d.id}/shuffle`,{method:'PUT',headers:JSONH,body:JSON.stringify({enabled:on})});
    d.shuffle=on;
    $('plStatus').textContent=on?'Riproduzione casuale attivata.':'Riproduzione casuale disattivata.';
  }catch(e){
    $('plShuffle').checked=!on;
    $('plStatus').textContent='Errore: '+e.message;
  }
};
$('plAck').onchange=async()=>{
  const d=devices.find(x=>String(x.id)===plDid());if(!d)return;
  const on=$('plAck').checked;
  try{
    await api(`/api/devices/${d.id}/ack`,{method:'PUT',headers:JSONH,body:JSON.stringify({enabled:on})});
    d.ack=on;
    $('plStatus').textContent=on?'Conferma di ricezione attivata.':'Conferma di ricezione disattivata.';
    pollStatus();
  }catch(e){
    $('plAck').checked=!on;
    $('plStatus').textContent='Errore: '+e.message;
  }
};
$('plAdd').onclick=()=>addItem('animation');
$('plAddText').onclick=()=>addItem('text');
$('plAddClock').onclick=()=>addItem('clock');
$('plAddPause').onclick=()=>addItem('pause');
$('plAddGraph').onclick=()=>addItem('graph');
$('plSave').onclick=savePlaylist;
$('plStart').onclick=startPlaylist;
$('plStop').onclick=stopPlaylist;
$('plReplace').onclick=()=>importPlaylist('replace');
$('plAppend').onclick=()=>importPlaylist('append');

$('newDevice').onclick=()=>openForm();
$('saveDevice').onclick=saveDevice;
$('cancelDevice').onclick=closeForm;
$('savePalette').onclick=savePalette;
$('msgSend').onclick=sendTestMessage;
$('msgQueueRefresh').onclick=loadMessageQueue;
$('msgQueueClear').onclick=clearMessageQueue;
$('msgDevice').addEventListener('change',()=>{renderMsgDoc();loadMessageQueue()});
$('play').onclick=play;
$('stop').onclick=stop;
$('showPreview').onchange=()=>{$('previewArea').classList.toggle('hidden',!$('showPreview').checked);if($('showPreview').checked)loadPreview()};
$('color').oninput=()=>{if($('showPreview').checked)loadPreview()};

/* ── Utenti e accesso ──────────────────────────────────────────────────────── */
let me=null, userRoles={}, users=[], editingUserId=null;
const isAdmin=()=>!!me&&me.role==='admin';
async function loadMe(){
  try{
    const d=await api('/api/auth/me');me=d.user;userRoles=d.roles||{};
    $('userName').textContent=me.username;$('userChip').classList.remove('hidden');
  }catch(e){}
}
function setUserMsg(id,text,err){const el=$(id);el.textContent=text||'';el.classList.toggle('error',!!err)}
function fmtDate(ts){return ts?new Date(ts*1000).toLocaleString(getAppLanguage()==='en'?'en-GB':'it-IT',{dateStyle:'short',timeStyle:'short'}):'—'}
async function openUsersSection(){
  closeUserForm();closeMyPasswordForm();setUserMsg('usersStatus','');setUserMsg('myAccountStatus','');
  if(!me)await loadMe();
  if(me){$('myUserName').textContent=me.username;$('myPwUser').value=me.username;$('myUserRole').textContent=userRoles[me.role]||me.role}
  $('usersSection').classList.toggle('hidden',!isAdmin());
  if(isAdmin())loadUsers();
}
async function loadUsers(){
  try{const d=await api('/api/users');users=d.users;userRoles=d.roles||userRoles;renderUsers()}
  catch(e){setUserMsg('usersStatus','Errore: '+e.message,true)}
}
function renderUsers(){
  const box=$('userList');box.replaceChildren();
  users.forEach(u=>{
    const row=document.createElement('div');row.className='board user-row'+(u.enabled?'':' disabled');
    const txt=document.createElement('div');
    const n=document.createElement('b');n.textContent=u.username;n.dataset.noTranslate='1';
    const badge=document.createElement('span');badge.className='badge';badge.textContent=userRoles[u.role]||u.role;
    const head=document.createElement('div');head.append(n,badge);
    if(me&&u.id===me.id){const self=document.createElement('span');self.className='badge';self.textContent='tu';head.append(self)}
    const info=document.createElement('span');info.className='muted';
    info.textContent=(u.enabled?'':'Disattivato · ')+'Ultimo accesso: '+fmtDate(u.last_login);
    txt.append(head,info);
    const act=document.createElement('div');act.className='board-actions';
    const ed=document.createElement('button');ed.type='button';ed.className='small';ed.textContent='Modifica';ed.onclick=()=>openUserForm(u);
    act.append(ed);
    if(!me||u.id!==me.id){const del=document.createElement('button');del.type='button';del.className='small danger';del.textContent='Elimina';del.onclick=()=>deleteUser(u);act.append(del)}
    row.append(txt,act);box.appendChild(row);
  });
}
function openUserForm(u){
  editingUserId=u?u.id:null;
  $('userFormTitle').textContent=u?'MODIFICA UTENTE':'NUOVO UTENTE';
  const sel=$('userFormRole');sel.replaceChildren();
  Object.entries(userRoles).forEach(([k,label])=>{const o=document.createElement('option');o.value=k;o.textContent=label;sel.appendChild(o)});
  sel.value=u?u.role:'admin';
  $('userFormName').value=u?u.username:'';$('userFormName').disabled=!!u;
  $('userFormPw').value='';$('userFormPw2').value='';
  $('userFormPwLabel').textContent=u?'NUOVA PASSWORD (VUOTA = INVARIATA)':'PASSWORD';
  $('userFormEnabled').checked=u?u.enabled:true;$('userFormEnabled').disabled=!!(u&&me&&u.id===me.id);
  $('userForm').classList.remove('hidden');setUserMsg('usersStatus','');
  (u?$('userFormPw'):$('userFormName')).focus();
}
function closeUserForm(){$('userForm').classList.add('hidden');editingUserId=null}
async function saveUser(){
  const pw=$('userFormPw').value;
  if((!editingUserId||pw)&&pw!==$('userFormPw2').value){setUserMsg('usersStatus','Le password non coincidono.',true);return}
  try{
    if(editingUserId){
      const body={role:$('userFormRole').value,enabled:$('userFormEnabled').checked};if(pw)body.password=pw;
      await api('/api/users/'+editingUserId,{method:'PUT',headers:JSONH,body:JSON.stringify(body)});
    }else{
      await api('/api/users',{method:'POST',headers:JSONH,body:JSON.stringify({username:$('userFormName').value.trim(),password:pw,role:$('userFormRole').value})});
    }
    closeUserForm();await loadUsers();setUserMsg('usersStatus','Utente salvato.');
  }catch(e){setUserMsg('usersStatus','Errore: '+e.message,true)}
}
async function deleteUser(u){
  if(!confirm(`Eliminare l'utente "${u.username}"?`))return;
  try{await api('/api/users/'+u.id,{method:'DELETE'});await loadUsers();setUserMsg('usersStatus','Utente eliminato.')}
  catch(e){setUserMsg('usersStatus','Errore: '+e.message,true)}
}
/* Credenziali per le fonti esterne: il segreto si scrive ma non torna mai dal server */
let editingCred=null;
const CRED_UI={
  homeassistant:{url:'INDIRIZZO DI HOME ASSISTANT',urlPh:'http://homeassistant.local:8123',secret:'TOKEN DI ACCESSO A LUNGO TERMINE',fields:['url','tls'],
    help:'Crea il token in Home Assistant: il tuo profilo → Sicurezza → Token di accesso a lungo termine. Poi usa il nodo Home Assistant nell’editor dei grafi.'},
  http:{url:'INDIRIZZO (URL)',urlPh:'https://api.esempio.it/v1/dati',secret:'TOKEN O CHIAVE API',fields:['url','header','tls'],
    help:'Il token viene inviato nell’intestazione indicata: con Authorization diventa «Authorization: Bearer token». Nessun nodo usa ancora le API HTTP: la credenziale è pronta per le prossime fonti.'},
  database:{url:'HOST O STRINGA DI CONNESSIONE',urlPh:'192.168.1.10:5432/dati',secret:'PASSWORD',fields:['url','user'],
    help:'Nessun nodo usa ancora i database: la credenziale è pronta per le prossime fonti.'},
  ftp:{url:'SERVER (HOST O HOST:PORTA)',urlPh:'ftp.esempio.it',secret:'PASSWORD',fields:['url','user','ftps','tls'],tls:'Verifica il certificato del server',
    help:'Server per il backup del database. Con FTPS la connessione e i dati viaggiano cifrati; senza, la password passa in chiaro. Scegli la destinazione in Backup del database.'},
  sftp:{url:'SERVER (HOST O HOST:PORTA)',urlPh:'nas.local:22',secret:'PASSWORD O PASSPHRASE DELLA CHIAVE',fields:['url','user','key','hostkey'],
    help:'Server per il backup del database. Accesso con password oppure con chiave privata (Ed25519, ECDSA o RSA, formato OpenSSH o PEM): se la chiave è protetta, scrivi la passphrase nel campo della password. L’impronta del server viene memorizzata al primo collegamento e controllata ai successivi.'},
  other:{url:'INDIRIZZO',urlPh:'',secret:'SEGRETO',fields:['url','user'],help:''},
};
let credKeyText='',credKeyDrop=false;     // chiave privata importata nel modulo (non ancora salvata)
async function openCredSection(){
  closeCredForm();setUserMsg('credStatus','');
  $('credSection').classList.toggle('hidden',!isAdmin());
  if(isAdmin()){await loadCredentials();renderCredentials()}
}
function renderCredentials(){
  const box=$('credList');box.replaceChildren();
  if(!credentials.length){const p=document.createElement('p');p.className='muted';p.textContent='Nessuna credenziale.';box.appendChild(p);return}
  credentials.forEach(c=>{
    const row=document.createElement('div');row.className='board user-row';
    const txt=document.createElement('div');
    const n=document.createElement('b');n.textContent=c.name;n.dataset.noTranslate='1';
    const badge=document.createElement('span');badge.className='badge';badge.textContent=credTypes[c.type]||c.type;
    const head=document.createElement('div');head.append(n,badge);
    const info=document.createElement('span');info.className='muted';
    const url=document.createElement('span');url.dataset.noTranslate='1';url.textContent=[c.url,c.username].filter(Boolean).join(' · ');
    const sec=document.createElement('span');sec.textContent=c.has_secret?'segreto impostato':'nessun segreto';
    info.append(url,url.textContent?' · ':'',sec);
    if(c.type==='sftp'&&c.has_key){const k=document.createElement('span');k.textContent='chiave impostata';info.append(' · ',k)}
    if(c.type==='ftp'){const k=document.createElement('span');k.textContent=c.ftps?'FTPS':'FTP in chiaro';info.append(' · ',k)}
    txt.append(head,info);
    const act=document.createElement('div');act.className='board-actions';
    if(['homeassistant','http','ftp','sftp'].includes(c.type)){const t=document.createElement('button');t.type='button';t.className='small';t.textContent='Prova';t.onclick=()=>testCred(c,t);act.append(t)}
    const ed=document.createElement('button');ed.type='button';ed.className='small';ed.textContent='Modifica';ed.onclick=()=>openCredForm(c);
    const del=document.createElement('button');del.type='button';del.className='small danger';del.textContent='Elimina';del.onclick=()=>deleteCred(c);
    act.append(ed,del);row.append(txt,act);box.appendChild(row);
  });
}
function credApplyType(){
  const ui=CRED_UI[$('credType').value]||CRED_UI.other;
  document.querySelectorAll('#credForm .cred-f').forEach(el=>{
    const f=[...el.classList].find(c=>c.startsWith('cred-')&&c!=='cred-f').slice(5);
    el.classList.toggle('hidden',!ui.fields.includes(f));
  });
  $('credUrlLabel').textContent=ui.url;$('credUrl').placeholder=ui.urlPh;
  $('credSecretLabel').textContent=ui.secret+(editingCred&&editingCred.has_secret?' (VUOTO = INVARIATO)':'');
  $('credHelp').textContent=ui.help;
  $('credTlsLabel').textContent=ui.tls||'Verifica il certificato HTTPS';
  credKeyInfo();
}
function credKeyInfo(){
  const has=credKeyText?true:(!credKeyDrop&&!!(editingCred&&editingCred.has_key));
  $('credKeyInfo').textContent=credKeyText?'chiave importata (da salvare)':has?'chiave impostata':'nessuna chiave';
  $('credKeyDrop').classList.toggle('hidden',!has);
}
async function credImportKey(file){
  if(!file)return;
  if(file.size>16384){setUserMsg('credStatus','Il file è troppo grande per essere una chiave privata.',true);return}
  const text=await file.text();
  if(!text.includes('PRIVATE KEY')){setUserMsg('credStatus','Il file non sembra una chiave privata (formato OpenSSH o PEM).',true);return}
  credKeyText=text;credKeyDrop=false;credKeyInfo();setUserMsg('credStatus','');
}
function openCredForm(c){
  editingCred=c||null;
  $('credFormTitle').textContent=c?'MODIFICA CREDENZIALE':'NUOVA CREDENZIALE';
  const sel=$('credType');sel.replaceChildren();
  Object.entries(credTypes).forEach(([k,label])=>{const o=document.createElement('option');o.value=k;o.textContent=label;sel.appendChild(o)});
  sel.value=c?c.type:'homeassistant';sel.disabled=!!c;
  $('credName').value=c?c.name:'';$('credUrl').value=c?c.url:'';$('credUser').value=c?c.username:'';
  $('credHeader').value=c?c.header:'';$('credSecret').value='';$('credTls').checked=c?c.verify_tls!==false:true;
  $('credFtps').checked=!!(c&&c.ftps);$('credHostKey').value=c?c.host_key||'':'';credKeyText='';credKeyDrop=false;
  credApplyType();$('credForm').classList.remove('hidden');setUserMsg('credStatus','');$('credName').focus();
}
function closeCredForm(){$('credForm').classList.add('hidden');editingCred=null;$('credSecret').value='';credKeyText='';credKeyDrop=false;$('credKeyFile').value=''}
async function saveCred(){
  const body={name:$('credName').value.trim(),type:$('credType').value,url:$('credUrl').value.trim(),username:$('credUser').value.trim(),
    header:$('credHeader').value.trim(),verify_tls:$('credTls').checked,secret:$('credSecret').value,
    ftps:$('credFtps').checked,host_key:$('credHostKey').value.trim(),private_key:credKeyText,remove_key:credKeyDrop&&!credKeyText};
  try{
    if(editingCred)await api('/api/credentials/'+editingCred.id,{method:'PUT',headers:JSONH,body:JSON.stringify(body)});
    else await api('/api/credentials',{method:'POST',headers:JSONH,body:JSON.stringify(body)});
    closeCredForm();await loadCredentials();renderCredentials();setUserMsg('credStatus','Credenziale salvata.');
    if(!$('backupSection').classList.contains('hidden'))renderBackupCreds();
    Object.keys(haEntCache).forEach(k=>delete haEntCache[k]);
  }catch(e){setUserMsg('credStatus','Errore: '+e.message,true)}
}
async function testCred(c,btn){
  btn.disabled=true;setUserMsg('credStatus','Prova di «'+c.name+'» in corso…');
  try{
    const r=await api(`/api/credentials/${c.id}/test`,{method:'POST'});setUserMsg('credStatus',`${c.name}: ${r.message}`,!r.ok);
    if(c.type==='sftp'&&r.ok&&!c.host_key){await loadCredentials();renderCredentials()}   // impronta appena memorizzata
  }
  catch(e){setUserMsg('credStatus','Errore: '+e.message,true)}
  finally{btn.disabled=false}
}
async function deleteCred(c){
  if(!confirm(`Eliminare la credenziale "${c.name}"? I nodi che la usano torneranno al valore predefinito.`))return;
  try{await api('/api/credentials/'+c.id,{method:'DELETE'});await loadCredentials();renderCredentials();setUserMsg('credStatus','Credenziale eliminata.')}
  catch(e){setUserMsg('credStatus','Errore: '+e.message,true)}
}

/* Backup del database verso FTP/SFTP: impostazioni e stato dell'ultimo invio */
let backupData=null;
async function openBackupSection(){
  $('backupSection').classList.toggle('hidden',!isAdmin());
  if(!isAdmin())return;
  setUserMsg('backupStatus','');
  try{backupData=await api('/api/backup')}catch(e){setUserMsg('backupStatus','Errore: '+e.message,true);return}
  const st=backupData.settings;
  const iv=$('backupInterval');iv.replaceChildren();
  const en=getAppLanguage()==='en';
  const label=m=>m<60?`${m} min`:m%1440===0?(m===1440?(en?'1 day':'1 giorno'):`${m/1440} ${en?'days':'giorni'}`):`${m/60} ${en?(m===60?'hour':'hours'):(m===60?'ora':'ore')}`;
  const opts=[...new Set([...(backupData.intervals||[]),st.interval])].sort((a,b)=>a-b);
  opts.forEach(m=>{const o=document.createElement('option');o.value=m;o.textContent=label(m);o.dataset.noTranslate='1';iv.appendChild(o)});
  iv.value=st.interval;$('backupFolder').value=st.folder||'';$('backupKeep').value=st.keep;
  renderBackupCreds();renderBackupInfo(backupData.status);
}
function renderBackupCreds(){
  if(!backupData)return;
  const sel=$('backupCred'),cur=Number(sel.value||backupData.settings.cred)||0;sel.replaceChildren();
  const off=document.createElement('option');off.value=0;off.textContent='Disattivato';sel.appendChild(off);
  credentials.filter(c=>c.type==='ftp'||c.type==='sftp').forEach(c=>{
    const o=document.createElement('option');o.value=c.id;o.textContent=`${c.name} (${c.type.toUpperCase()})`;o.dataset.noTranslate='1';sel.appendChild(o);
  });
  sel.value=[...sel.options].some(o=>Number(o.value)===cur)?cur:0;
}
function renderBackupInfo(st){
  const en=getAppLanguage()==='en',L=(it,e)=>en?e:it;
  const when=t=>new Date(t*1000).toLocaleString(en?'en-GB':'it-IT',{dateStyle:'short',timeStyle:'short'});
  const parts=[];
  if(st.running)parts.push(L('Backup in corso…','Backup running…'));
  parts.push(st.last_upload?L(`Ultimo invio: ${when(st.last_upload)} (${st.last_file})`,`Last upload: ${when(st.last_upload)} (${st.last_file})`):L('Nessun backup inviato finora.','No backup uploaded yet.'));
  if(st.last_check)parts.push(L(`Ultimo controllo: ${when(st.last_check)}`,`Last check: ${when(st.last_check)}`));
  const el=$('backupInfo');el.dataset.noTranslate='1';el.textContent=parts.join(' · ');
  if(st.last_error)setUserMsg('backupStatus',L(`Ultimo errore (${when(st.last_error_at)}): `,`Last error (${when(st.last_error_at)}): `)+st.last_error,true);
}
function backupBody(){return {cred:Number($('backupCred').value)||0,interval:Number($('backupInterval').value),folder:$('backupFolder').value.trim(),keep:Number($('backupKeep').value)||0}}
async function saveBackup(){
  try{
    const d=await api('/api/backup',{method:'PUT',headers:JSONH,body:JSON.stringify(backupBody())});
    backupData.settings=d.settings;setUserMsg('backupStatus',d.settings.cred?'Impostazioni del backup salvate.':'Backup disattivato.');
  }catch(e){setUserMsg('backupStatus','Errore: '+e.message,true)}
}
async function runBackup(){
  const btn=$('runBackup');btn.disabled=true;
  try{
    const b=backupBody(),s=backupData.settings;
    if(b.cred!==s.cred||b.interval!==s.interval||b.folder!==s.folder||b.keep!==s.keep){await saveBackup()}   // prima le modifiche non salvate
    setUserMsg('backupStatus','Backup in corso…');
    const r=await api('/api/backup/run',{method:'POST'});
    setUserMsg('backupStatus',r.message,!r.ok);renderBackupInfo({...r.status,last_error:''});
  }catch(e){setUserMsg('backupStatus','Errore: '+e.message,true)}
  finally{btn.disabled=false}
}
function openMyPasswordForm(){['myPwCurrent','myPwNew','myPwNew2'].forEach(id=>$(id).value='');$('myPasswordForm').classList.remove('hidden');setUserMsg('myAccountStatus','');$('myPwCurrent').focus()}
function closeMyPasswordForm(){$('myPasswordForm').classList.add('hidden')}
async function saveMyPassword(){
  if($('myPwNew').value!==$('myPwNew2').value){setUserMsg('myAccountStatus','Le password non coincidono.',true);return}
  try{
    await api('/api/auth/me/password',{method:'PUT',headers:JSONH,body:JSON.stringify({current:$('myPwCurrent').value,new:$('myPwNew').value})});
    closeMyPasswordForm();setUserMsg('myAccountStatus','Password cambiata. Le altre sessioni sono state chiuse.');
  }catch(e){setUserMsg('myAccountStatus','Errore: '+e.message,true)}
}
async function logout(){
  try{await fetch('/api/auth/logout',{method:'POST'})}catch(e){}
  location.replace('/login');
}
$('logoutBtn').onclick=logout;
$('newUser').onclick=()=>openUserForm();
// I campi password stanno in <form> propri: senza, Chrome unisce tutti i campi della pagina in un solo modulo e
// propone le password su quello che li precede (era l'FPS dell'editor). Si salva sempre con i pulsanti.
['myPasswordForm','userForm','deviceForm','credForm'].forEach(id=>$(id).addEventListener('submit',e=>e.preventDefault()));
$('newCred').onclick=()=>openCredForm();
$('saveCred').onclick=saveCred;
$('cancelCred').onclick=closeCredForm;
$('credType').onchange=credApplyType;
$('credKeyPick').onclick=()=>$('credKeyFile').click();
$('credKeyFile').onchange=e=>{credImportKey(e.target.files[0]);e.target.value=''};
$('credKeyDrop').onclick=()=>{credKeyText='';credKeyDrop=true;credKeyInfo()};
$('backupForm').addEventListener('submit',e=>e.preventDefault());
$('saveBackup').onclick=saveBackup;
$('runBackup').onclick=runBackup;
document.addEventListener('pixelanim:languagechange',()=>{if(backupData&&!$('backupSection').classList.contains('hidden'))openBackupSection()});
$('saveUser').onclick=saveUser;
$('cancelUser').onclick=closeUserForm;
$('changeMyPassword').onclick=openMyPasswordForm;
$('saveMyPassword').onclick=saveMyPassword;
$('cancelMyPassword').onclick=closeMyPasswordForm;

loadMe();
loadGraphs();
loadAnimations();
loadDevices();
