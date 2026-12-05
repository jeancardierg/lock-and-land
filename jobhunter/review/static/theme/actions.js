/* What the pages' buttons and fields do. The app window runs no inline handlers (onclick="…": see the window's
   Content Security Policy in desktop/window.py), so an element names one of the page's actions instead:
     <button data-click="tab" data-args='["review"]'>   calls tab("review") with `this` set to the button
   A page lists its actions once with jhActions({tab, save, ...}); a name that isn't listed does nothing, so markup
   slipped into a page can't reach any other function (fetch, say) this way.
   data-change, data-input and data-keydown work the same way. data-args is a JSON list (left out: no arguments).
   In a page's templates, jhOn('click','cvAct',c.id,'build') writes both attributes, escaped.
   Only the innermost element with data-click handles a click, so a button inside a clickable row doesn't also
   toggle the row (what event.stopPropagation() did); data-click="" takes the click and does nothing. */
(function(){
var A={};
window.jhActions=function(o){for(var k in o)A[k]=o[k]};
function run(type,e){var a='data-'+type,t=e.target,el=t&&t.closest?t.closest('['+a+']'):null;if(!el)return;
  var name=el.getAttribute(a),f=Object.prototype.hasOwnProperty.call(A,name)?A[name]:null;if(!name)return;
  if(typeof f!=='function'){console.error('no page action '+name);return}
  var args=[];try{args=JSON.parse(el.getAttribute('data-args')||'[]')}catch(x){console.error('bad data-args on '+name);return}
  return f.apply(el,args)}
['click','change','input','keydown'].forEach(function(type){document.addEventListener(type,function(e){run(type,e)})});
var E={'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'};
window.jhOn=function(type,name){var args=[].slice.call(arguments,2);
  return 'data-'+type+'="'+name+'"'+(args.length?' data-args="'+JSON.stringify(args).replace(/[&<>"']/g,function(c){return E[c]})+'"':'')};
})();
