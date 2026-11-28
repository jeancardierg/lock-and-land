/* The EN | ES switch in every page header. The page arrives already in the chosen language (review/pages.py);
   switching saves the choice in the app and reloads the page. A floating note on the switch says that notes the
   local AI wrote take a while longer: they are translated in the background (jobhunter/i18n/ai_text.py). It shows
   on hover or keyboard focus, and for a few seconds after a switch. */
(function(){
var L=window.JH_LANG||'en',other=function(){return L==='es'?'en':'es'};
function label(b){var to=other();b.textContent=to.toUpperCase();
  b.setAttribute('aria-label',NOTE[to].title);b.lang=to}
// The note is written in the language you switch TO (hovering ES reads in Spanish, EN in English), and the note
// shown after a switch is in the new language. So it is not marked for page translation: both copies live here.
var NOTE={
  es:{title:'Cambiar a español',body:'Casi toda la app cambia de idioma al momento. Las notas que escribió la IA local se traducen en segundo plano, así que la traducción completa puede tardar unos minutos.',
      done:'App en español'},
  en:{title:'Switch to English',body:'Most of the app changes language at once. Notes written by the local AI are translated in the background, so the full translation can take a few minutes.',
      done:'App in English'}};
var tip=null,hideT=0;
function hint(b,ms,code){var n=NOTE[code]||NOTE.en,head=ms?n.done:n.title;
  if(!tip){tip=document.createElement('div');tip.id='jh-lang-hint';tip.className='jh-hint';tip.setAttribute('role','tooltip');document.body.appendChild(tip)}
  tip.lang=code;tip.innerHTML='<b>'+head+'</b><br>'+n.body;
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
  b.addEventListener('mouseenter',function(){hint(b,0,other())});b.addEventListener('mouseleave',unhint);
  b.addEventListener('focus',function(){hint(b,0,other())});b.addEventListener('blur',unhint);
  document.addEventListener('keydown',function(e){if(e.key==='Escape')unhint()});
  // just switched: say it once in the new language
  try{if(sessionStorage.getItem('jh_lang_hint')){sessionStorage.removeItem('jh_lang_hint');setTimeout(function(){hint(b,8000,L)},300)}}catch(e){}}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',mount);else mount();
})();
