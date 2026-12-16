/* File pickers in the app's language (QA R5): the web view's own "Choose File / No file chosen" follows Windows, not
   the EN | ES switch. Every visible file input gets our button and file name; the input itself still does the work. */
(function(){
function name(inp){var f=inp.files||[];return f.length>1?f.length+' ⟦files chosen⟧':f.length?f[0].name:'⟦No file chosen⟧'}
function wrap(inp){if(inp.dataset.jhPick||inp.hidden||inp.type!=='file')return;inp.dataset.jhPick='1';
  var b=document.createElement('button');b.type='button';b.className='btn jh-pick';b.textContent=inp.multiple?'⟦Choose files⟧':'⟦Choose file⟧';
  var s=document.createElement('span');s.className='muted jh-pick-name';s.textContent=name(inp);
  b.addEventListener('click',function(){inp.click()});inp.addEventListener('change',function(){s.textContent=name(inp)});
  inp.classList.add('jh-pick-input');inp.parentNode.insertBefore(b,inp);inp.parentNode.insertBefore(s,inp.nextSibling)}
function scan(root){(root.querySelectorAll?root:document).querySelectorAll('input[type=file]').forEach(wrap)}
window.jhFilePick=scan;
function start(){scan(document);new MutationObserver(function(ms){ms.forEach(function(m){m.addedNodes.forEach(function(n){if(n.nodeType===1){if(n.matches&&n.matches('input[type=file]'))wrap(n);else scan(n)}})})}).observe(document.body,{childList:true,subtree:true})}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',start);else start();
})();
