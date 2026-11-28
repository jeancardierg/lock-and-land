/* The EN | ES switch in every page header. The page arrives already in the chosen language (review/pages.py);
   switching saves the choice in the app and reloads the page. A floating note on the switch says that notes the
   local AI wrote take a while longer: they are translated in the background (jobhunter/i18n/ai_text.py). It shows
   on hover or keyboard focus, and for a few seconds after a switch. */
(function(){
var L=window.JH_LANG||'en';
function label(b){var to=L==='es'?'en':'es';b.textContent=to.toUpperCase();
  var t=to==='es'?'Cambiar a español':'Switch to English';b.setAttribute('aria-label',t);b.lang=to}
var HINT='⟦Most of the app changes language at once. Notes written by the local AI are translated in the background, so the full translation can take a few minutes.⟧';
var tip=null,hideT=0;
function hint(b,ms){if(!tip){tip=document.createElement('div');tip.id='jh-lang-hint';tip.className='jh-hint';tip.setAttribute('role','tooltip');document.body.appendChild(tip)}
  tip.innerHTML='<b>'+(L==='es'?'Switch to English':'Cambiar a español')+'</b><br>'+HINT;
  b.setAttribute('aria-describedby','jh-lang-hint');
  var r=b.getBoundingClientRect(),w=Math.min(300,window.innerWidth-24);tip.style.width=w+'px';
  tip.style.top=Math.round(r.bottom+8)+'px';tip.style.left=Math.round(Math.max(12,Math.min(r.right-w,window.innerWidth-w-12)))+'px';
  tip.classList.add('on');clearTimeout(hideT);if(ms)hideT=setTimeout(unhint,ms)}
function unhint(){clearTimeout(hideT);if(tip)tip.classList.remove('on')}
window.jhSetLang=async function(to){
  try{const r=await fetch('/api/ui/lang',{method:'POST',headers:{'Content-Type':'application/json','X-Jobhunter':'1'},body:JSON.stringify({lang:to})});
    if(!r.ok)throw new Error(r.statusText)}catch(e){return}
  try{sessionStorage.setItem('jh_lang_hint','1')}catch(e){}
  if(window.jhReload)window.jhReload();else location.reload()};
function mount(){var b=document.getElementById('jh-lang');
  if(!b){b=document.createElement('button');b.id='jh-lang';b.className='jh-lang';var th=document.getElementById('jh-theme');
    if(th&&th.parentNode)th.parentNode.insertBefore(b,th);else(document.querySelector('header')||document.body).appendChild(b)}
  b.type='button';label(b);b.onclick=function(){window.jhSetLang(L==='es'?'en':'es')};
  b.addEventListener('mouseenter',function(){hint(b)});b.addEventListener('mouseleave',unhint);
  b.addEventListener('focus',function(){hint(b)});b.addEventListener('blur',unhint);
  document.addEventListener('keydown',function(e){if(e.key==='Escape')unhint()});
  // just switched: say it once in the new language
  try{if(sessionStorage.getItem('jh_lang_hint')){sessionStorage.removeItem('jh_lang_hint');setTimeout(function(){hint(b,8000)},300)}}catch(e){}}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',mount);else mount();
})();
