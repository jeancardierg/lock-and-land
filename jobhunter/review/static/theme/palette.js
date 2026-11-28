/* Themes: ready-made colour sets and your own colours, always readable.
   A theme is four colours per mode (background, card, text, accent). Everything else (muted text, chips, input
   edges, focus ring, OK/warning/problem colours, text on the accent) is worked out from them, then nudged until each
   pair meets WCAG AA: 4.5:1 for text, 3:1 for input edges and the focus ring. check() lists anything still failing
   and fix() moves your own colours to the nearest ones that pass. Saved as jh_palette in the window preferences.
   Runs in the page (window.JHPalette) and in tests (node, module.exports). */
(function(root){
var PRESETS={
  lockland:{name:'Lock & Land',light:{bg:'#f7f7f5',card:'#ffffff',ink:'#1d1d1b',acc:'#c2410c'},dark:{bg:'#161614',card:'#1f1f1c',ink:'#ecebe6',acc:'#f26b2a'}},
  contrast:{name:'High contrast',light:{bg:'#ffffff',card:'#ffffff',ink:'#000000',acc:'#9a2c00'},dark:{bg:'#000000',card:'#0b0b0b',ink:'#ffffff',acc:'#ffb37a'}},
  ocean:{name:'Ocean',light:{bg:'#f3f7fa',card:'#ffffff',ink:'#14212b',acc:'#1d5f9e'},dark:{bg:'#0f1820',card:'#16222c',ink:'#e6eef4',acc:'#5aa9e6'}},
  forest:{name:'Forest',light:{bg:'#f4f7f2',card:'#ffffff',ink:'#1a2418',acc:'#2f6b3a'},dark:{bg:'#121811',card:'#1a2219',ink:'#e7eee3',acc:'#6cc07a'}}
};
var STATUS={light:{ok:'#17732f',warn:'#8f5500',bad:'#c0241b'},dark:{ok:'#4cc26e',warn:'#e0a643',bad:'#ff6b5f'}};
function hex(h){h=String(h||'').trim().replace('#','');if(h.length===3)h=h.split('').map(function(c){return c+c}).join('');
  if(!/^[0-9a-f]{6}$/i.test(h))return null;return '#'+h.toLowerCase()}
function rgb(h){h=hex(h);return [parseInt(h.slice(1,3),16),parseInt(h.slice(3,5),16),parseInt(h.slice(5,7),16)]}
function toHex(c){return '#'+c.map(function(x){x=Math.max(0,Math.min(255,Math.round(x)));return (x<16?'0':'')+x.toString(16)}).join('')}
function mix(a,b,t){var x=rgb(a),y=rgb(b);return toHex([0,1,2].map(function(i){return x[i]+(y[i]-x[i])*t}))}
function lum(h){return rgb(h).map(function(v){v/=255;return v<=0.04045?v/12.92:Math.pow((v+0.055)/1.055,2.4)})
  .reduce(function(s,v,i){return s+v*[0.2126,0.7152,0.0722][i]},0)}
function ratio(a,b){var x=lum(a),y=lum(b);return (Math.max(x,y)+0.05)/(Math.min(x,y)+0.05)}
// move fg toward the colour that contrasts with all the backgrounds until it reaches the target ratio
function reach(fg,bgs,target,end){end=end||(lum(bgs[0])>0.18?'#000000':'#ffffff');var c=fg;
  for(var i=0;i<=40;i++){c=mix(fg,end,i/40);if(bgs.every(function(b){return ratio(c,b)>=target}))return c}return end}
function derive(base,mode){
  var bg=hex(base.bg),card=hex(base.card),ink=hex(base.ink),acc=hex(base.acc);
  var darkUI=lum(card)<0.18, st=STATUS[darkUI?'dark':'light'];
  var chip=mix(card,ink,0.06), line=mix(card,ink,0.12), field=darkUI?mix(card,'#000000',0.35):card;
  var surfaces=[bg,card,chip,field], far=darkUI?'#ffffff':'#000000';
  var t={bg:bg,card:card,chip:chip,ink:ink,line:line,field:field,acc:acc};
  t.ink=reach(ink,surfaces,7,far);
  t.muted=reach(mix(t.ink,card,0.4),surfaces,4.5,far);
  t['field-line']=reach(mix(card,t.ink,0.42),[card,field,bg],3,far);
  t.ok=reach(st.ok,surfaces,4.5,far);t.warn=reach(st.warn,surfaces,4.5,far);t.bad=reach(st.bad,surfaces,4.5,far);
  var on=['#ffffff','#161614',t.ink].sort(function(a,b){return ratio(b,acc)-ratio(a,acc)})[0];
  t['on-acc']=on;
  t.focus=ratio(acc,card)>=3&&ratio(acc,bg)>=3?acc:reach(acc,[card,bg],3,far);
  t.claim=mix(card,'#3b82f6',darkUI?0.22:0.1);
  return t}
var TEXT=[['ink','bg'],['ink','card'],['ink','chip'],['ink','field'],['muted','bg'],['muted','card'],['muted','chip'],['muted','field'],
  ['ok','card'],['ok','chip'],['warn','card'],['warn','chip'],['bad','card'],['bad','chip'],['acc','bg'],['acc','card'],['on-acc','acc'],['ink','claim']];
var EDGES=[['field-line','card'],['field-line','field'],['field-line','bg'],['focus','card'],['focus','bg']];
function check(t){var out=[];
  TEXT.forEach(function(p){var r=ratio(t[p[0]],t[p[1]]);if(r<4.5)out.push({fg:p[0],bg:p[1],ratio:r,need:4.5})});
  EDGES.forEach(function(p){var r=ratio(t[p[0]],t[p[1]]);if(r<3)out.push({fg:p[0],bg:p[1],ratio:r,need:3})});
  return out}
// your four colours, moved just enough that everything passes: text and accent first; if that is not enough,
// the background and card are eased toward white (light mode) or black (dark mode) a little at a time.
// mode ('light' or 'dark') says which look the colours are for; without it the card's own lightness decides
function fix(base,mode){var b0={bg:hex(base.bg),card:hex(base.card),ink:hex(base.ink),acc:hex(base.acc)};
  var dark=mode?mode==='dark':lum(b0.card)<0.18, near=dark?'#000000':'#ffffff', far=dark?'#ffffff':'#000000', b;
  for(var s=0;s<=20;s++){
    b={bg:mix(b0.bg,near,s/20),card:mix(b0.card,near,s/20),ink:b0.ink,acc:b0.acc};
    // the page background has to sit on the same side as the card, or no text colour can suit both
    if((lum(b.bg)<0.18)!==dark)b.bg=b.card;
    b.ink=reach(b.ink,[b.bg,b.card,mix(b.card,b.ink,0.06)],7,far);
    b.acc=reach(b.acc,[b.bg,b.card],4.5,far);
    var t=derive(b);if(ratio(t['on-acc'],b.acc)<4.5)b.acc=reach(b.acc,[t['on-acc']],4.5,far);
    if((lum(b.card)<0.18)===dark&&!check(derive(b)).length)return b}
  return b}
function valid(p){return !!(p&&['light','dark'].every(function(m){return p[m]&&['bg','card','ink','acc'].every(function(k){return hex(p[m][k])})}))}
var API={PRESETS:PRESETS,derive:derive,check:check,fix:fix,ratio:ratio,hex:hex,mix:mix,valid:valid};
if(typeof module!=='undefined'&&module.exports)module.exports=API;else root.JHPalette=API;
})(this);
