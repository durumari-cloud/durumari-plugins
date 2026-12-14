/* Only server-returned data enters these views. No decision or restore is submitted. */
(()=>{
 const css=document.createElement('style');css.textContent=`.domain-view{display:grid;gap:var(--space-3);align-content:start;min-width:0}.domain-view p{white-space:pre-wrap;overflow-wrap:anywhere}.domain-grid{display:grid;grid-template-columns:minmax(0,1fr);gap:var(--space-3);min-width:0}.domain-meta{color:var(--text-muted);font-size:var(--text-label)}.domain-error{color:var(--w-danger-text);font-size:var(--text-label)}.domain-place{color:var(--text);font-size:var(--text-label);font-weight:600}.domain-saved>.w-btnrow,.domain-body>.w-btnrow{justify-content:flex-end}.domain-compare{display:grid;gap:var(--space-3);min-width:0}.domain-diff{display:grid;grid-template-columns:minmax(0,1fr);gap:var(--space-3);min-width:0}.domain-diff>.before{border-top:3px solid var(--danger-border)}.domain-diff>.after{border-top:3px solid var(--success-fill)}.domain-diff pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;line-height:1.7;margin:0}.domain-timeline{display:grid;gap:var(--space-3);margin-left:var(--space-2);padding-left:var(--space-4);border-left:2px solid var(--neutral-border);min-width:0}.domain-timeline>.w-card{position:relative}.domain-timeline>.w-card::before{content:'';position:absolute;left:-24px;top:20px;width:10px;height:10px;border-radius:var(--radius-pill);background:var(--surface);border:2px solid var(--brand)}.w-btnrow{display:flex;flex-wrap:wrap;gap:var(--space-2)}.domain-view .w-card>label{display:flex;align-items:center;gap:var(--space-2);margin:0;font-size:var(--text-label)}@container widget (min-width:640px){.domain-grid{grid-template-columns:repeat(auto-fit,minmax(280px,1fr))}.domain-diff{grid-template-columns:1fr 1fr}}`;document.head.append(css);
 const root=document.createElement('section');root.className='domain-view';root.setAttribute('aria-label','작업 결과 상세');root.hidden=true;document.querySelector('main').append(root);
 const handlers=[];let epoch=0;
 const el=(tag,text,cls)=>{const n=document.createElement(tag);n.textContent=typeof text==='string'?text:'';if(cls)n.className=cls;return n;};
 function clear(){epoch++;root.hidden=true;root.replaceChildren();placeLabel('');}
 function start(title,subtitle){clear();globalView=false;clearResultDocument();window.durumariExplorer?.clear();document.querySelector('.result').hidden=true;ws.hidden=true;root.hidden=false;const header=el('header','','w-view-head');header.append(el('h2',title),el('p',subtitle));root.append(header);return epoch;}
 // A card inside a card would nest boxes: it becomes a ruled row of the outer card instead.
 function card(title,body,parent=root){const nested=parent.classList?.contains('w-card')||parent.classList?.contains('w-row');const n=el('section','',nested?'w-row domain-card':'w-card domain-card');if(title)n.append(el('h3',title));if(body)n.append(el('p',body));parent.append(n);return n;}
 function button(parent,title,fn){const b=el('button',title);b.onclick=async()=>{b.disabled=true;try{await fn();}catch{if(parent.isConnected)parent.append(el('p','결과를 확인하지 못했어요. 현재 권한과 연결을 확인해 주세요.','domain-error'));}finally{b.disabled=false;}};let row=parent.lastElementChild?.classList.contains('w-btnrow')?parent.lastElementChild:null;if(!row){row=el('div','','w-btnrow');parent.append(row);}row.append(b);return b;}
 // Status words pick the chip tone; the word is always written, so the colour never carries the meaning alone.
 const toneOf=text=>/실패|거절|반려|만료됨|작업 만료|취소|철회|충돌|오류|불가/.test(text)?'danger':/대기|필요|일부|보고|후보|검토|보류|미확인|아님|미리보기|처리 중|확인 중|대체/.test(text)?'warning':/완료|저장|현재 효력|채택|승인|확인함|확인됨|읽음|가져왔/.test(text)?'success':'brand';
 function badge(parent,text){let row=[...parent.children].find(child=>child.classList.contains('w-chips'));if(!row){row=el('div','','w-chips');const title=[...parent.children].find(child=>/^H[1-6]$/.test(child.tagName));if(title)title.after(row);else parent.prepend(row);}const chip=el('span',text,'w-chip');chip.dataset.tone=toneOf(text);row.append(chip);}
 // Why a follow-up call failed, in words a person can act on. The write itself is never in doubt here.
 const reasons={client_update_required:'두루마리 플러그인이 오래됐어요. 업데이트한 뒤 다시 열어 주세요.',forbidden:'이 문서를 읽을 권한이 없어요.',insufficient_scope:'이 연결에 읽기 권한이 없어요.',membership_required:'이 공간의 멤버가 아니에요.',not_found:'문서를 찾지 못했어요.',receipt_mismatch:'읽어 온 판본이 저장 결과와 달라서 표시하지 않아요.',project_rate_limited:'요청이 많아 잠시 거절됐어요. 조금 뒤 다시 불러와 주세요.',request_busy:'서버가 바빠 잠시 거절됐어요. 조금 뒤 다시 불러와 주세요.'};
 function reasonOf(cause){
  if(cause?.message==='timeout')return'20초 안에 응답이 오지 않았어요. 이 앱이 위젯의 조회 요청을 두루마리로 전달하지 않았을 수 있어요.';
  if(cause?.message==='host')return'이 앱이 위젯의 조회 요청을 처리하지 않았어요'+(cause.hostMessage?' ('+cause.hostMessage+')':'')+'. 두루마리 웹에서 문서를 열어 확인할 수 있어요.';
  const code=cause?.code||cause?.message;
  if(typeof code==='string'&&Object.hasOwn(reasons,code))return reasons[code];
  if(typeof code==='string'&&/^[a-z][a-z0-9_]{0,63}$/.test(code)&&code!=='tool')return'서버가 조회를 거절했어요 ('+code+').';
  return'이유를 받지 못했어요.';
 }
 // The header names where the card's write landed; other views keep the connection's own label.
 function placeLabel(text){const label=document.getElementById('connection-label');if(!label)return;if(!label.dataset.defaultLabel)label.dataset.defaultLabel=label.textContent;label.textContent=text||label.dataset.defaultLabel;}
 function placeOf(source){const p=source?.place;const name=part=>typeof p?.[part]?.name==='string'&&p[part].name.trim()?p[part].name.trim():'';return{cloud:name('cloud'),space:name('space')};}
 function documentBody(doc){return(doc.sections||[]).map(s=>s.text||'').join('\n\n');}
 // Document text is drawn with the shared Markdown rules; a title the view already shows is not repeated.
 function body(text,title){return durumariMarkdown.section(typeof text==='string'?text:'',title);}
 // A view reads with the target its tool call used: project_ref, or target_project_id on an account connection.
 function target(meta){return typeof meta?.project_ref==='string'?{project_ref:meta.project_ref}:typeof meta?.target_project_id==='string'?{target_project_id:meta.target_project_id}:{};}
 async function read(ref,id,revision,view,after){const args={...(ref&&typeof ref==='object'?ref:typeof ref==='string'?{project_ref:ref}:{}),context_id:id,revision,view:view||'document',budget_tokens:4000};if(after!=null&&after!=='')args.after=after;return dataTool('durumari_context_read',args);}
 function sourceButton(parent,ref,source){if(!source?.context_id)return;button(parent,source.section_id?'이 구간 원문 보기':'근거 원문 보기',async()=>{const token=epoch;const doc=await read(ref,source.context_id,source.revision);if(token!==epoch)return;if(doc.id!==source.context_id||(source.revision&&doc.revision!==source.revision))throw new Error('source_changed');
  if(source.section_id){// Move to the exact cited section; a changed section hash is never shown as the cited text.
   let page=doc,section=(page.sections||[]).find(item=>item?.id===source.section_id);const seen=new Set();
   // The cited section may sit beyond the first budgeted page; follow the same revision's cursor.
   while(!section&&page.next_after!=null&&page.next_after!==''&&!seen.has(page.next_after)&&seen.size<50){seen.add(page.next_after);page=await read(ref,source.context_id,doc.revision,'document',page.next_after);if(token!==epoch)return;if(page.id!==source.context_id||page.revision!==doc.revision)throw new Error('source_changed');section=(page.sections||[]).find(item=>item?.id===source.section_id);}
   if(!section){parent.append(el('p','인용한 구간을 원문에서 찾지 못했어요.','domain-error'));return;}
   if(source.sha256&&section.sha256!==source.sha256){parent.append(el('p','인용한 구간의 내용이 바뀌어 원문을 표시하지 않아요.','domain-error'));return;}
   const block=card(doc.title||'근거 원문','',parent);block.append(body(section.text));const details=el('details','');details.append(el('summary','출처 정보'),el('p',[section.id,section.sha256,'버전 '+doc.revision].filter(Boolean).join(' · ')));block.append(details);return;}
  card(doc.title||'근거 원문','',parent).append(body(documentBody(doc)));});}
 function accept(value){const meta=value?._meta?.domain;if(!meta)return false;let source;try{source=canonical(value);}catch{return false;}if(source?.error)return false;for(const handler of handlers)if(handler(source,meta,value))return true;return false;}
 function history(source,meta){
  if(meta.tool!=='durumari_context_version'||meta.action!=='history')return false;
  start('문서의 변화 살펴보기','판본과 당시 상태를 확인해요. 조회만으로 복원되지 않아요.');
  const list=el('div','','domain-timeline');root.append(list);
  for(const item of source.items||[]){const c=card('버전 '+item.revision,[item.state,item.created_at,item.summary].filter(x=>typeof x==='string').join(' · '),list);sourceButton(c,target(meta),{context_id:meta.context_id,revision:item.revision});}
  if(!list.childNodes.length)card('표시할 이력이 없어요','현재 권한에서 반환된 이력이 없어요.');return true;
 }
 // The saved document is named from the receipt at once; reading its text is a separate step that may be slow
 // or fail, and neither hides which document was saved (issue 1167).
 function changes(source,meta){
  if(!['durumari_context_save','durumari_context_revise','durumari_context_operation','durumari_context_version'].includes(meta.tool)||meta.action==='history')return false;
  const valid=source?.status==='stored'&&typeof source.project_id==='string'&&typeof source.context_id==='string'&&Number.isSafeInteger(source.revision)&&source.revision>0;
  if(!valid)return false;
  const action=meta.action||({'durumari_context_save':'create','durumari_context_revise':'patch'}[meta.tool])||'recover';
  const title=({create:'새 Context를 저장했어요',patch:'Context를 수정했어요',delete:'Context를 삭제했어요',restore:'과거 판본을 복원했어요',recover:'저장 결과를 확인했어요'})[action]||'저장 결과';
  const ref=target(meta),token=start(title,'서버 저장 확인 · 버전 '+source.revision);
  const doc=card('','');doc.classList.add('domain-saved');
  const name=el('h3',typeof meta.title==='string'&&meta.title?meta.title:'제목 확인 중');doc.append(name);
  badge(doc,action==='delete'?'삭제 완료':'저장 완료');badge(doc,'버전 '+source.revision);
  // Which cloud and space the write landed in (issue: a person with several spaces could not tell).
  const place=placeOf(source);
  if(place.cloud||place.space){const where=[place.cloud&&'구름 '+place.cloud,place.space&&'공간 '+place.space].filter(Boolean).join(' · ');placeLabel([place.cloud,place.space].filter(Boolean).join(' › '));const line=el('p',where,'domain-place');line.setAttribute('aria-label','저장 위치 '+where);doc.append(line);}
  else doc.append(el('p','공간 ID '+source.project_id+' (서버가 구름·공간 이름을 보내지 않았어요)','domain-meta'));
  doc.append(el('p','해당 작업 시점의 결과예요.','domain-meta'));
  // A title the server returns wins; until one is known the document ID still tells which document it was.
  const id=el('p','문서 ID '+source.context_id,'domain-meta');id.hidden=true;doc.append(id);
  const named=(value,read)=>{if(typeof value==='string'&&value.trim()){name.textContent=value;id.hidden=true;}else if(name.textContent==='제목 확인 중'){name.textContent=read?'제목 없는 문서':'제목을 확인하지 못했어요';id.hidden=false;}};
  const link=typeof source.web_url==='string'?source.web_url:'';
  if(link&&action!=='delete')button(doc,'문서 열기',async()=>{await openLink(link);});
  else if(meta.project_ref&&source.request_key)button(doc,'브라우저에서 결과 보기',async()=>{const task=await dataTool('durumari_context_result_browser',{project_ref:meta.project_ref,stored_request_key:source.request_key,request_key:crypto.randomUUID()});if(token!==epoch)return;await openLink(task.browser_url);if(token===epoch)doc.append(el('p','같은 저장 결과를 브라우저에서 열었어요.','domain-meta'));});
  if(action==='delete'){
   button(doc,'문서 이력 보기',async()=>{const value=await dataTool('durumari_context_version',{action:'history',context_id:source.context_id,...ref});if(token===epoch)history(value,{...meta,action:'history',context_id:source.context_id});});
   // The deleted document is named from its last version; a failed lookup leaves the ID, never an error.
   if(Number.isSafeInteger(meta.base_revision))read(ref,source.context_id,meta.base_revision).then(before=>{if(token===epoch&&before?.id===source.context_id)named(before.title,true);else if(token===epoch)named();},()=>{if(token===epoch)named();});else named();
   return true;}
  const content=card('저장된 본문','');content.classList.add('domain-body');
  const state=(text,cls)=>{const p=el('p',text,cls);p.setAttribute('role','status');content.replaceChildren(content.firstElementChild,p);return p;};
  // The connection reads the saved text right after the write and sends it with the result, so the
  // card needs no call back through the host; a host that drops the view's own calls still shows it.
  const matches=doc=>doc&&doc.id===source.context_id&&doc.project_id===source.project_id&&doc.revision===source.revision;
  let carried=matches(meta.document)?meta.document:null;
  const load=async()=>{
   state('본문을 불러오는 중이에요.','domain-meta');
   let after;
   if(carried){after=carried;carried=null;}
   else try{after=await read(ref,source.context_id,source.revision);if(token!==epoch)return;
    if(!matches(after))throw new Error('receipt_mismatch');}
   catch(cause){if(token!==epoch)return;named();state('본문을 불러오지 못했어요. 저장은 완료됐어요.','domain-error');const why=el('p','이유: '+reasonOf(cause),'domain-meta');why.setAttribute('role','status');content.append(why);button(content,'본문 다시 불러오기',load);return;}
   named(after.title,true);content.replaceChildren(content.firstElementChild,body(documentBody(after)));if(after.truncated)badge(content,'일부 범위');
   // Only a patch has an earlier version to compare; a new document has none, and that is not an error.
   if(action!=='patch'||!Number.isSafeInteger(meta.base_revision)||meta.base_revision>=source.revision)return;
   root.querySelector('.domain-compare')?.remove();
   const compare=el('div','','domain-compare');root.append(compare);const note=el('p','변경 전 판본(버전 '+meta.base_revision+')을 불러오는 중이에요.','domain-meta');note.setAttribute('role','status');compare.append(note);
   try{const before=await read(ref,source.context_id,meta.base_revision);if(token!==epoch)return;
    if(before.id!==source.context_id||before.project_id!==source.project_id||before.revision!==meta.base_revision)throw new Error('before_unverified');
    const comparison=el('div','','domain-diff');compare.replaceChildren(comparison);const a=card('변경 전 · 버전 '+before.revision,'',comparison),b=card('변경 후 · 버전 '+after.revision,'',comparison);a.classList.add('before');b.classList.add('after');a.append(body(documentBody(before)));b.append(body(documentBody(after)));if(before.truncated||after.truncated)compare.append(el('p','반환된 일부 범위를 비교해요. 전체 변경 내역은 아니에요.','domain-meta'));}
   catch(cause){if(token===epoch){note.textContent='변경 전 판본(버전 '+meta.base_revision+')을 불러오지 못해 비교는 표시하지 않아요. 저장된 본문은 위에서 볼 수 있어요. 이유: '+reasonOf(cause);note.className='domain-error';}}
  };
  load();return true;
 }
 handlers.push(history,changes);
 window.durumariDomain={accept,clear,handlers,start,card,button,badge,el,root,read,target,sourceButton,documentBody,body,get epoch(){return epoch;}};
})();
