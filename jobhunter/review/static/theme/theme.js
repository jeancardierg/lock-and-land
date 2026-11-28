/* Light/dark and colour themes for every page. Runs in <head> before anything is drawn, so a dark choice never flashes white.
   The choice is saved as jh_theme ("light" or "dark"); with nothing saved the page follows the system.
   A colour theme (Configuration > Appearance) is saved as jh_palette: {"preset":"ocean"} or your own four colours per
   mode. Its full set of colours is worked out by palette.js and laid over theme.css; with none saved theme.css is used. */
(function(){
var K='jh_theme',d=document.documentElement,mq=window.matchMedia?window.matchMedia('(prefers-color-scheme: dark)'):null;
var SUN='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="4.5"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>';
var MOON='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true"><path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z"/></svg>';
var PAL='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true"><path d="M12 3a9 9 0 1 0 0 18c1.1 0 1.8-.8 1.8-1.7 0-.5-.2-.9-.5-1.2-.3-.3-.5-.7-.5-1.2 0-1 .8-1.7 1.8-1.7H17a4 4 0 0 0 4-4C21 6.6 17 3 12 3z"/><circle cx="7.5" cy="11" r="1.2" fill="currentColor"/><circle cx="10.5" cy="7.2" r="1.2" fill="currentColor"/><circle cx="15" cy="7.5" r="1.2" fill="currentColor"/></svg>';
function saved(){try{var v=window.localStorage.getItem(K);return v==='dark'||v==='light'?v:null}catch(e){return null}}
function system(){return mq&&mq.matches?'dark':'light'}
function current(){return saved()||system()}
var PK='jh_palette',P=window.JHPalette,TOK=['bg','card','chip','ink','muted','line','field','field-line','focus','ok','warn','bad','acc','on-acc','claim'];
function readPalette(){try{var v=window.localStorage.getItem(PK);return v?JSON.parse(v):null}catch(e){return null}}
// the saved theme as {light:{bg,card,ink,acc},dark:{...}}, or null for the built-in Lock & Land colours
function resolve(p){if(!p||!P)return null;if(p.preset)return p.preset!=='lockland'&&P.PRESETS[p.preset]||null;return P.valid(p)?p:null}
function paint(){var s=d.style,p=resolve(readPalette()),t=p&&P.derive(p[current()]);
  // never lay down a set that fails a contrast check: the built-in colours stay instead
  if(!t||P.check(t).length){TOK.forEach(function(k){s.removeProperty('--'+k)});return}
  TOK.forEach(function(k){s.setProperty('--'+k,t[k])})}
function sync(){paint();var b=document.getElementById('jh-theme');if(!b)return;var dark=current()==='dark';
  var t=dark?'⟦Switch to light mode (Ctrl+Shift+L)⟧':'⟦Switch to dark mode (Ctrl+Shift+L)⟧';
  b.title=t;b.setAttribute('aria-label',t);b.setAttribute('aria-pressed',dark?'true':'false');b.innerHTML=dark?SUN:MOON}
function apply(t){if(t)d.setAttribute('data-theme',t);else d.removeAttribute('data-theme');sync()}
window.jhTheme=current;
window.jhSetTheme=function(t){if(t!=='dark'&&t!=='light')t=null;
  try{if(t)window.localStorage.setItem(K,t);else window.localStorage.removeItem(K)}catch(e){}
  apply(t);try{document.dispatchEvent(new CustomEvent('jh-theme',{detail:current()}))}catch(e){}};
window.jhPalette=readPalette;
window.jhSetPalette=function(p){try{if(p)window.localStorage.setItem(PK,JSON.stringify(p));else window.localStorage.removeItem(PK)}catch(e){}
  paint();try{document.dispatchEvent(new CustomEvent('jh-palette',{detail:p}))}catch(e){}};
window.jhToggleTheme=function(){window.jhSetTheme(current()==='dark'?'light':'dark')};
apply(saved());
if(mq){var f=function(){if(!saved()){sync();try{document.dispatchEvent(new CustomEvent('jh-theme',{detail:current()}))}catch(e){}}};if(mq.addEventListener)mq.addEventListener('change',f);else if(mq.addListener)mq.addListener(f)}
document.addEventListener('keydown',function(e){if((e.ctrlKey||e.metaKey)&&e.shiftKey&&!e.altKey&&(e.key==='L'||e.key==='l')){e.preventDefault();window.jhToggleTheme()}});
function mount(){var b=document.getElementById('jh-theme');
  if(!b){b=document.createElement('button');b.id='jh-theme';b.className='jh-theme';var h=document.querySelector('header');(h||document.body).appendChild(b)}
  b.type='button';b.onclick=window.jhToggleTheme;sync();
  // next to it, a way to the colour themes (Configuration > Appearance)
  var c=document.getElementById('jh-colours');
  if(!c){c=document.createElement('button');c.id='jh-colours';c.className='jh-theme';b.parentNode.insertBefore(c,b.nextSibling)}
  c.type='button';c.innerHTML=PAL;c.title=c.getAttribute('aria-label')||'⟦Colour themes⟧';c.setAttribute('aria-label',c.title);
  c.onclick=function(){var el=document.getElementById('appearance');if(el){el.scrollIntoView({behavior:'smooth'});return}
    var u='/configuration#appearance';if(window.jhGo)window.jhGo(u);else location.href=u}}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',mount);else mount();
})();
