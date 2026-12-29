/* Catálogo inicial */
let homeData={analyses:[],references:[],studies:[]},homeTab='analyses',homeLimit=30;
let homeSelecting=false,homeFavorites=false,homeBusy=false,homeVisibleItems=[];
const homeSelected=new Map();
const homeKey=r=>r.kind+':'+r.id;
function setHomeVisible(visible){
 document.body.classList.toggle('home-mode',visible);
 $('homeScreen').hidden=!visible;$('workspace').hidden=visible;
 if(visible){$('resumeWorkspace').hidden=!state.datasets.reference&&!state.datasets.sample&&!state.lastAnalysis;$('recentSearch').focus()}
}
function resetWorkspace(){
 state.workFolder=null;state.datasets={reference:null,sample:null};state.selected={reference:new Set(),sample:new Set()};
 state.curves={reference:null,sample:null};state.restoredBundles={reference:null,sample:null};state.currentReference=null;
 state.folderCollapsed={reference:new Set(),sample:new Set()};state.activeRole='reference';clearActiveMeasurementView();
 $('projectTitle').textContent='Selecciona una carpeta de trabajo';$('folderPath').textContent='Usa el botón de carpeta para comenzar.';
 $('nickname').value='';$('activeChip').textContent='SIN CARPETA';
 for(const role of ['reference','sample']){
  $(role+'Name').textContent=role==='reference'?'Referencia':'Analito';
  $(role+'Path').textContent='Sin carpeta seleccionada';$(role+'Count').textContent='0 archivos';$(role+'Files').innerHTML='';
 }
 renderAll();
}
function withWorkspaceReplacement(action){
 if(state.lastAnalysis&&!state.lastSavedProjectId&&!state.lastCompletedRecord?.id){
  showModal('Cambiar de análisis','<p class="modal-intro">La medición actual no está guardada como proyecto. Puedes volver a ella desde Inicio o reemplazarla.</p>',[
   {label:'Cancelar'},{label:'Reemplazar',primary:true,action:()=>{closeModal();action()}}
  ]);
 }else action();
}
function clearHomeSelection(){homeSelected.clear();homeSelecting=false}
async function refreshHome(){
 try{homeData=await api('home_catalog');renderHome()}
 catch(e){$('recentList').textContent=e.message||String(e)}
}
function dateHome(r){return r.timestamp?new Date(r.timestamp*1000).toLocaleString('es-MX',{dateStyle:'medium',timeStyle:'short'}):'Fecha no disponible'}
function homeMatches(r,q){return [r.title,r.reference,r.project,r.notes,r.species].join(' ').toLocaleLowerCase().includes(q)}
function renderHome(){
 const q=$('recentSearch').value.trim().toLocaleLowerCase();
 homeVisibleItems=(homeData[homeTab]||[]).filter(r=>(!homeFavorites||r.pinned)&&homeMatches(r,q));
 homeVisibleItems.sort((a,b)=>Number(Boolean(b.pinned))-Number(Boolean(a.pinned)));
 const shown=homeVisibleItems.slice(0,homeLimit);
 $('recentCount').textContent=homeVisibleItems.length+' registros';
 $('recentMore').classList.toggle('hidden',homeVisibleItems.length<=homeLimit);
 $('recentList').className='recent-list'+(homeTab==='studies'?' project-grid':'');
 $('recentList').innerHTML=shown.map((r,i)=>{
  const selected=homeSelected.has(homeKey(r)),star=r.pinned?'★ ':'';
  const select=homeSelecting?`<span class="home-check" aria-hidden="true">${selected?'☑':'☐'}</span>`:'';
  if(homeTab==='studies'){
   const samples=r.samples||[],measurements=r.measurements||[];
   return `<button class="project-tile ${selected?'chosen':''}" data-home-item="${i}" ${homeSelecting?`aria-pressed="${selected}"`:''}>
    <span class="tile-top"><span class="folder-mark">▰</span>${select|| (r.pinned?'★':'')}</span>
    <b>${esc(r.title)}</b><small>${esc(r.notes||'Sin notas')}</small>
    <span class="tile-count">${samples.length} muestras · ${measurements.length} mediciones</span></button>`;
  }
  const isRef=homeTab==='references';
  const detail=isRef?`${r.standard?'Estándar':'Referencia'} · ${r.species||r.notes||'Sin notas'}`:`${r.reference} · ${dateHome(r)}`;
  const stat=isRef?(r.r2==null?'':`R² ${Number(r.r2).toFixed(4)}`):(r.percent==null?'—':Number(r.percent).toFixed(2)+' %');
  return `<div class="recent-row"><button class="recent-card ${selected?'chosen':''}" data-home-item="${i}" ${homeSelecting?`aria-pressed="${selected}"`:''}>
   <span class="recent-icon">${isRef?'R':'Φ'}</span><span class="recent-info"><b>${star}${esc(r.title)}</b><small>${esc(detail)}</small></span>
   <strong>${esc(stat)}</strong>${select||'<span aria-hidden="true">›</span>'}</button>
   ${!homeSelecting&&r.notebook?`<button class="recent-notebook button-secondary" data-home-nb="${i}" title="Abrir cuaderno de Wolfram">.nb</button>`:''}</div>`;
 }).join('')||'<div class="home-empty">No hay registros que coincidan.</div>';
 $('createHomeStudy').classList.toggle('hidden',homeTab!=='studies');
 $('selectionActions').classList.toggle('hidden',!homeSelecting);
 $('selectionCount').textContent=homeSelected.size+' seleccionados';
 $('editHome').disabled=homeSelected.size!==1;$('deleteHome').disabled=!homeSelected.size;$('pinHome').disabled=!homeSelected.size;
 $('pinHome').textContent=homeSelected.size&&[...homeSelected.values()].every(r=>r.pinned)?'☆ Quitar favoritos':'★ Añadir a favoritos';
 $('selectHome').textContent=homeSelecting?'Cancelar selección':'Seleccionar';
 $('selectHome').setAttribute('aria-pressed',String(homeSelecting));
 $('favoritesOnly').textContent=homeFavorites?'★ Favoritos':'☆ Favoritos';
 $('favoritesOnly').setAttribute('aria-pressed',String(homeFavorites));
 document.querySelectorAll('[data-home-tab]').forEach(b=>{b.classList.toggle('active',b.dataset.homeTab===homeTab);b.setAttribute('aria-current',b.dataset.homeTab===homeTab?'page':'false')});
}
function toggleHomeItem(r){if(r.kind==='unfiled'){showStudy(r);return}const key=homeKey(r);homeSelected.has(key)?homeSelected.delete(key):homeSelected.set(key,r);renderHome()}
async function openHomeItem(r){
 if(homeBusy)return;
 if(r.kind==='study'||r.kind==='unfiled'){showStudy(r);return}
 withWorkspaceReplacement(async()=>{
  homeBusy=true;
  try{
   const record=await api(r.kind==='reference'?'get_home_reference':'get_saved_analysis',...(r.kind==='reference'?[r.id]:[r.kind,r.id]));
   if(!record)throw Error('El registro ya no existe.');
   resetWorkspace();
   if(r.kind==='reference'){await openSavedReferenceRecord(record)}
   else if(r.kind==='project'){await loadSavedProject(r.id);if(!state.lastAnalysis)throw Error('No se pudo abrir el proyecto.')}
   else {await activateAnalysisRecord(record);if(!state.lastAnalysis)throw Error('No se pudo abrir el análisis.')}
   setHomeVisible(false);
  }catch(e){toast(e.message||String(e))}finally{homeBusy=false}
 });
}
function showStudy(study){
 const samples=study.samples||[],measurements=study.measurements||[];
 const rows=samples.map(s=>{
  const links=measurements.filter(m=>String(m.sample_id)===String(s.id));
  const parent=samples.find(p=>String(p.id)===String(s.parent_id));
  return `<section class="study-sample"><b>${esc(s.name)}</b><small>${esc(s.kind==='parent'?'Muestra madre':s.kind==='daughter'?'Muestra hija':'Serie')}${parent?' · '+esc(parent.name):''}</small>
   ${links.map(m=>{const i=homeData.analyses.findIndex(a=>a.kind==='project'&&String(a.id)===String(m.source_project_id));return i<0?'<small>Medición no disponible</small>':`<button class="button-secondary" data-study-analysis="${i}">Abrir ${esc(m.label||homeData.analyses[i].title)} · ${Number(homeData.analyses[i].percent||0).toFixed(2)} %</button>`}).join('')}</section>`;
 }).join('');
 showModal(study.title,`<p class="modal-intro">${esc(study.notes||'Sin notas del proyecto.')}</p><div class="study-details">${rows||'<p>No hay muestras registradas.</p>'}</div>`,[{label:'Cerrar'}],'PROYECTO');
 $('modalBody').onclick=e=>{const b=e.target.closest('[data-study-analysis]');if(b){closeModal();openHomeItem(homeData.analyses[Number(b.dataset.studyAnalysis)])}};
}
async function manageSelected(action,updates={}){
 const items=[...homeSelected.values()],errors=[];
 for(const r of items){try{const out=await api('manage_home_item',r.kind,r.id,action,updates);if(out?.error)errors.push(r.title+': '+out.error)}catch(e){errors.push(r.title+': '+e.message)}}
 clearHomeSelection();await refreshHome();toast(errors.length?errors.join(' · '):'Cambios guardados.');
}
$('createHomeStudy').onclick=()=>showCreateMeasurementProject(()=>refreshHome());
$('selectHome').onclick=()=>{homeSelecting=!homeSelecting;homeSelected.clear();renderHome()};
$('favoritesOnly').onclick=()=>{homeFavorites=!homeFavorites;clearHomeSelection();renderHome()};
$('selectAllHome').onclick=()=>{for(const r of homeVisibleItems.slice(0,homeLimit))if(r.kind!=='unfiled')homeSelected.set(homeKey(r),r);renderHome()};
$('pinHome').onclick=()=>{const pinned=![...homeSelected.values()].every(r=>r.pinned);manageSelected('pin',{pinned})};
$('editHome').onclick=()=>{
 const r=[...homeSelected.values()][0];if(!r||homeSelected.size!==1)return;
 const notes=r.kind==='study'||r.kind==='reference';
 showModal('Editar registro',`<label class="full-label">Nombre<input id="homeEditName" value="${esc(r.title)}"></label>${notes?`<label class="full-label">Notas<textarea id="homeEditNotes">${esc(r.notes||'')}</textarea></label>`:''}`,[
  {label:'Cancelar'},{label:'Guardar',primary:true,action:()=>{const title=$('homeEditName').value.trim();if(!title){toast('Escribe un nombre.');return}const updates={title};if(notes)updates.notes=$('homeEditNotes').value;closeModal();manageSelected('edit',updates)}}
 ]);
};
$('deleteHome').onclick=()=>{
 if(!homeSelected.size)return;
 const study=homeTab==='studies';
 showModal('Confirmar eliminación',`<p class="modal-intro">¿Eliminar ${homeSelected.size} registro(s)? ${study?'Se eliminará el proyecto contenedor y sus vínculos. Las mediciones guardadas se conservarán.':'Esta acción elimina los registros seleccionados. Si eliminas mediciones guardadas como proyectos, se quitarán sus vínculos de las carpetas. Los análisis conservan sus copias de referencias.'}</p>`,[
  {label:'Cancelar'},{label:'Eliminar',danger:true,action:()=>{closeModal();manageSelected('delete')}}
 ]);
};
$('recentList').onclick=async e=>{
 const nb=e.target.closest('[data-home-nb]');
 if(nb){const r=homeVisibleItems[Number(nb.dataset.homeNb)];toast('Preparando cuaderno…');try{const out=await api('open_saved_notebook',r.kind,r.id);if(out?.error)toast(out.error)}catch(err){toast(err.message)}return}
 const b=e.target.closest('[data-home-item]');if(!b)return;
 const r=homeVisibleItems[Number(b.dataset.homeItem)];if(!r)return;
 homeSelecting?toggleHomeItem(r):openHomeItem(r);
};
document.querySelectorAll('[data-home-tab]').forEach(b=>b.onclick=()=>{homeTab=b.dataset.homeTab;homeLimit=30;clearHomeSelection();$('recentSearch').value='';renderHome()});
$('recentSearch').oninput=()=>{homeLimit=30;clearHomeSelection();renderHome()};
$('recentMore').onclick=()=>{homeLimit+=30;renderHome()};
$('resumeWorkspace').onclick=()=>setHomeVisible(false);
$('homeBtn').onclick=async()=>{setHomeVisible(true);clearHomeSelection();await refreshHome()};
$('homeNew').onclick=()=>withWorkspaceReplacement(()=>{
 showModal('Nueva medición','<p class="modal-intro">Elige cómo incorporar la referencia para la nueva medición.</p>',[
  {label:'Cancelar'},
  {label:'Referencia guardada',action:async()=>{closeModal();resetWorkspace();setHomeVisible(false);try{await loadReferences();showChooseReference()}catch(e){toast(e.message)}}},
  {label:'Elegir carpeta de referencia',primary:true,action:async()=>{closeModal();resetWorkspace();setHomeVisible(false);await openFolder('reference')}}
 ]);
});
window.addEventListener('pywebviewready',async()=>{try{state.equipments=await api('get_equipments');await refreshHome()}catch(e){toast(e.message||String(e))}});
