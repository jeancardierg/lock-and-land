/* The stats line and the tab counts, the same on every page (QA R1). The review page passes its own queue data to
   llStats after each load; every other page asks /api/header once when it opens. */
(function(){
window.llStats=function(d){var s=document.getElementById('stat');if(!s||!d)return;
  var n=(d.review_n!=null?d.review_n:(d.review||[]).length),w=(d.waiting_n!=null?d.waiting_n:(d.waiting||[]).length);
  s.textContent=`⟦${n} to review · ${w} waiting · ${d.submitted_today}/${d.daily_cap} sent today⟧`+(d.profile_missing?' ⟦· ⚠ facts profile missing: nothing can be scored (see Configuration)⟧':d.profile_approved?'':' ⟦· profile not approved yet⟧')+(d.workers_alive?'':' ⟦· ⚠ background work stopped: quit Lock & Land from its icon and open it again⟧');
  var tw=document.getElementById('t-waiting'),tr=document.getElementById('t-recruiters');
  if(tw)tw.textContent=`⟦Waiting for you (${w})⟧`;
  if(tr)tr.textContent=d.recruiters_open?`⟦Recruiters (${d.recruiters_open})⟧`:'⟦Recruiters⟧'};
function own(){if(window.LL_OWN_STATS||!document.getElementById('stat'))return;
  fetch('/api/header',{headers:{'X-Lock-And-Land':'1'}}).then(function(r){return r.ok?r.json():null}).then(window.llStats).catch(function(){})}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',own);else own();
})();
