/* The app's own question box, used instead of the browser's plain "This page says" confirm() (QA finding 12 / S19).
   llAsk(question, {detail, yes, no, alt}) returns a Promise of true (the yes button) or false (no, Esc, a click outside),
   or 'alt' for the optional third button.
   The question comes first and the buttons say what they do. It opens inside the window, on top of the page. */
(function(){
window.llAsk=function(q,o){o=o||{};return new Promise(function(done){
  var old=document.getElementById('ll-ask');if(old)old.remove();
  var d=document.createElement('div');d.id='ll-ask';
  d.setAttribute('style','position:fixed;inset:0;z-index:2147483646;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif');
  var b=document.createElement('div');b.setAttribute('role','alertdialog');b.setAttribute('aria-modal','true');b.setAttribute('aria-labelledby','ll-ask-q');
  b.setAttribute('style','background:var(--card,#fff);color:var(--ink,#1d1d1b);border:1px solid var(--line,#e3e2dc);border-radius:14px;padding:22px 24px;max-width:480px;width:calc(100% - 32px);max-height:calc(100vh - 40px);overflow:auto;box-shadow:0 10px 40px rgba(0,0,0,.3)');
  var h=document.createElement('h2');h.id='ll-ask-q';h.textContent=String(q);h.setAttribute('style','font-size:17px;margin:0 0 8px;white-space:pre-line');b.appendChild(h);
  if(o.detail){var p=document.createElement('p');p.textContent=String(o.detail);p.setAttribute('style','margin:0 0 14px;color:var(--muted,#66655f);font-size:14px;white-space:pre-line');b.appendChild(p)}
  var row=document.createElement('div');row.setAttribute('style','display:flex;gap:8px;justify-content:flex-end;flex-wrap:wrap;margin-top:12px');
  var bs='font:inherit;padding:8px 16px;border-radius:9px;cursor:pointer;border:1px solid var(--field-line,#c9c8c1);background:var(--card,#fff);color:var(--ink,#1d1d1b)';
  var fin=function(v){d.remove();document.removeEventListener('keydown',key,true);done(v)};
  var key=function(e){if(e.key==='Escape'){e.preventDefault();e.stopPropagation();fin(false)}};
  var no=document.createElement('button');no.type='button';no.id='ll-ask-no';no.textContent=o.no||'⟦Cancel⟧';no.setAttribute('style',bs);no.onclick=function(){fin(false)};
  var yes=document.createElement('button');yes.type='button';yes.id='ll-ask-yes';yes.textContent=o.yes||'⟦OK⟧';
  yes.setAttribute('style',bs+';background:var(--acc,#c2410c);border-color:var(--acc,#c2410c);color:var(--on-acc,#fff)');yes.onclick=function(){fin(true)};
  if(o.alt){var alt=document.createElement('button');alt.type='button';alt.id='ll-ask-alt';alt.textContent=o.alt;alt.setAttribute('style',bs);alt.onclick=function(){fin('alt')};row.appendChild(alt)}
  row.appendChild(no);row.appendChild(yes);b.appendChild(row);d.appendChild(b);
  d.addEventListener('click',function(e){if(e.target===d)fin(false)});
  document.addEventListener('keydown',key,true);document.body.appendChild(d);(o.danger?no:yes).focus();
})};
})();
