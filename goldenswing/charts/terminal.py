"""Interactive terminal page: live candles from the engine's stack.

Served by ``terminal_server`` (same origin, ``/api`` fetches only —
no CDN, no external assets). The page itself holds no market data:
every TF switch fetches that timeframe's bars, and a 30s poll
refreshes the current timeframe + the freshness banner.

The workspace overlays come from ``charts.structure``, measured on
the frame's own bars: named session levels (the last completed
sessions' highs/lows), the session range band, swings with HH/LH/
HL/LL labels, breaks and failed breaks, liquidity sweeps, FVGs,
volatility regime, and the expected path — a drawn line joining
measured swing points to the named session target (the prior
session's low), marked as a projection, never a forecast.  Missing
overlays are listed on the page, never invented.

The default view is the analysis itself, not a charting tool
(owner correction 2026-11-23): on load only the reference set
renders — candles, named session levels, the Friday range band,
the expected path.  The session levels and the path ARE the read
(where price came from, where it is expected to go), not
decoration and not one toggle among many.  Every other overlay
stays available behind its toggle, and every control (the
multi-timeframe strip, timeframe buttons, theme, date navigation,
toggles) sits collapsed behind one "Chart controls" disclosure,
so a person opening the page sees the analysis at a glance.
Toggling an overlay re-fetches the frame with that overlay set;
the server's default frames payload carries only the reference
structure.

Studies provenance, stated on the page: candles + session shading
come from the live stack; nearby levels, zone band, Fib+OTE and
premium/discount come from the LATEST SIGNAL's studies (served by
the engine, labeled with that signal's id and time). No signal yet
means those toggles show nothing — never invented levels.

Light theme is the default (the owner's reference chart is light,
blue up candles / black down candles).  Historical navigation:
pick a date and the page shows the bars up to then, with the
structure measured on those bars only — what was knowable then.
The multi-timeframe strip shows each TF's own measured state
(trend from its own swings, regime from its own ATR).

Read-only except one banner: when the journal holds an active
broker/journal divergence, a resolving-alert banner (shape after
21st.dev's Resolving Alert Banner, @dhxwhy: the warning owns its
own fix — action runs in place, busy state, success folds away,
error stays with retry) offers the token-auth'd clearance through
``POST /api/divergences/resolve``. No divergence, no banner. There
is still no order or command endpoint for the page to call.

Design (2026-12-12 charts lane, design-first hunt): Trading Desk
terminal style (Emergent Mind
https://www.emergentmind.com/chart-prompts/trading-desk — amber
brand block, mono type, hairlines, filled active tab), trading-
terminal design system (cyan/coral data colours, dense panels),
Dribbble Crypto Trading Platform dark UI
(https://dribbble.com/shots/27517302-Crypto-Trading-Platform-Dark-Web3-UI).
Per-surface font: IBM Plex Mono stack — distinct from signal web
serif and signal page Roboto Mono. Light default kept (owner
reference chart); dark theme is the amber-on-black terminal.
"""
from __future__ import annotations

import html
import re
import unicodedata

TERMINAL_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GoldenSwing terminal</title>
<style>
*{box-sizing:border-box}
body{background:var(--bg);color:var(--txt);margin:0;padding:0;
 font-family:'IBM Plex Mono','Cascadia Mono',ui-monospace,monospace}
body[data-theme="dark"]{--bg:#000000;--txt:#e8e8e8;--panel:#0a0a0a;--line:#3a3a3a;--grid:#242424;--muted:#8c8c8c;--gold:#ffa028;--btn:#141414;--live:#1fd65f;--stale:#ff4040;--chip:#141414}
body[data-theme="light"]{--bg:#f4f5f7;--txt:#131722;--panel:#ffffff;--line:#c9ced6;--grid:#e3e7ee;--muted:#5a6472;--gold:#b45309;--btn:#eceff4;--live:#00897b;--stale:#d32f2f;--chip:#ffffff}
#cmdbar{display:flex;align-items:center;gap:12px;flex-wrap:wrap;
 padding:10px 16px;border-bottom:1px solid var(--line);background:var(--panel)}
#brand{background:var(--gold);color:#000;font-weight:700;font-size:13px;
 letter-spacing:.08em;padding:4px 10px;text-transform:uppercase}
h1{font-size:15px;margin:0;font-weight:700;letter-spacing:.04em;text-transform:uppercase}
h1 .inst{color:var(--gold)}
#fresh{margin-left:auto;font-size:13px;font-weight:700;letter-spacing:.03em}
#fresh .live{color:var(--live)}#fresh .stale{color:var(--stale)}
main{padding:12px 16px;max-width:1440px;margin:0 auto}
#prov{color:var(--muted);font-size:12px;margin-bottom:4px}
#missing{color:var(--muted);font-size:12px;margin-bottom:10px}
#controls{margin-bottom:10px;border:1px solid var(--line);background:var(--panel);padding:8px 12px}
#controls summary{cursor:pointer;color:var(--gold);font-size:12px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;padding:4px 0}
#tfs{display:inline-flex;border:1px solid var(--line);margin:8px 12px 8px 0}
button.tf{background:transparent;color:var(--muted);border:0;border-right:1px solid var(--line);
 padding:8px 16px;font:inherit;font-size:13px;font-weight:700;cursor:pointer;min-height:40px}
button.tf:last-child{border-right:0}
button.tf.on{background:var(--gold);color:#000}
button#theme-btn,button.nav{background:var(--btn);color:var(--txt);border:1px solid var(--line);
 padding:8px 14px;margin:8px 6px 8px 0;font:inherit;font-size:13px;cursor:pointer;min-height:40px}
button#theme-btn:hover,button.nav:hover{border-color:var(--gold);color:var(--gold)}
#toggles{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
#toggles label{display:flex;align-items:center;gap:6px;min-height:40px;padding:0 12px;
 border:1px solid var(--line);background:var(--chip);font-size:12px;cursor:pointer;color:var(--muted)}
#toggles label:has(input:checked){border-color:var(--gold);color:var(--gold);font-weight:700}
#toggles input{accent-color:var(--gold);width:16px;height:16px}
#mtf{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
#mtf .chip{border:1px solid var(--line);padding:6px 10px;font-size:12px;cursor:pointer;background:var(--chip);color:var(--muted)}
#mtf .chip.on{border-color:var(--gold);color:var(--txt)}
#mtf .chip .t{font-weight:700;color:var(--gold)}
#navrow{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:8px 0}
#navrow input{padding:8px;border:1px solid var(--line);background:var(--bg);color:var(--txt);font:inherit;font-size:13px;min-height:40px}
#hist{color:var(--muted);font-size:12px}
#wrap{position:relative;background:var(--panel);border:1px solid var(--line)}
canvas{display:block;width:100%;height:620px;touch-action:none}
#readout{font-size:13px;color:var(--gold);min-height:20px;margin:8px 0;font-weight:700}
#foot{color:var(--muted);font-size:11px;margin-top:10px;line-height:1.6;border-top:1px solid var(--line);padding-top:8px}
#divergences{display:none;border:1px solid var(--stale);padding:12px;margin:12px 16px 0;background:var(--panel)}
#divergences .dtitle{font-weight:700;color:var(--stale);margin-bottom:6px}
#divergences .drow{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:8px}
#divergences .dnote{flex:1 1 100%;font-size:13px}
#divergences input{padding:8px;border:1px solid var(--line);background:var(--bg);color:var(--txt);font:inherit;font-size:13px}
#divergences button{background:var(--stale);color:#fff;border:0;padding:8px 14px;font:inherit;font-size:13px;font-weight:700;cursor:pointer}
#divergences button:disabled{opacity:.55;cursor:wait}
#divergences .derr{color:var(--stale);font-size:13px}
#divergences .dok{color:var(--live);font-size:13px}
</style></head><body data-theme="light">
<header id="cmdbar"><span id="brand">GoldenSwing</span>
<h1 id="title">Terminal · <span class="inst">__INSTRUMENT__</span></h1>
<div id="fresh">Connecting…</div></header>
<div id="divergences" role="alert"></div>
<main>
<div id="prov"></div>
<div id="missing"></div>
<details id="controls"><summary>Chart controls</summary>
<div id="mtf"></div>
<div id="tfs"><button class="tf" data-tf="M5">M5</button><button class="tf" data-tf="M15">M15</button><button class="tf" data-tf="M30">M30</button><button class="tf" data-tf="H1">H1</button><button class="tf" data-tf="H4">H4</button><button class="tf" data-tf="D1">D1</button></div>
<div><button id="theme-btn">Dark theme</button></div>
<div id="toggles"><label><input type="checkbox" id="ov-sess"> Sessions</label><label><input type="checkbox" id="ov-nearby"> Nearby levels</label><label><input type="checkbox" id="ov-fib"> Fib + OTE</label><label><input type="checkbox" id="ov-prem"> Premium/Discount</label><label><input type="checkbox" id="ov-zone"> Signal zone</label><label><input type="checkbox" id="ov-slevels" checked> Session levels</label><label><input type="checkbox" id="ov-srange" checked> Session range</label><label><input type="checkbox" id="ov-swings"> Swings</label><label><input type="checkbox" id="ov-breaks"> Breaks</label><label><input type="checkbox" id="ov-fvg"> FVGs</label><label><input type="checkbox" id="ov-liq"> Liquidity</label><label><input type="checkbox" id="ov-vol"> Vol expansion</label><label><input type="checkbox" id="ov-path" checked> Expected path</label></div>
<div id="navrow"><input type="datetime-local" id="jump" step="3600"><button class="nav" id="jump-go">Go to date</button><button class="nav" id="jump-prev">◀ day</button><button class="nav" id="jump-next">day ▶</button><button class="nav" id="jump-latest">Latest</button><span id="hist"></span></div>
</details>
<div id="wrap"><canvas id="cv" width="900" height="620"></canvas></div>
<div id="readout">Hover a candle for its values. Scroll to zoom, drag to pan, double-click to reset.</div>
<div id="foot">Read-only view — it never trades; the one write is a token-auth'd divergence clearance when the banner shows. Orders stay on the engine / Telegram path. Polls every 30s; a stale feed is labeled stale, never shown as live. The expected path joins measured swings to the named session target — an annotation, not a forecast.</div>
</main>
<script>
const cv=document.getElementById('cv'),ctx=cv.getContext('2d');
const PALETTES={dark:{UP:'#26a69a',DN:'#ef5350',GOLD:'#f7b924',TXT:'#e0e0e0',GRID:'#2a3242',PANEL:'#0b0e13'},
  light:{UP:'#1a5fd7',DN:'#111111',GOLD:'#8a6d00',TXT:'#1a1d23',GRID:'#d5dae2',PANEL:'#ffffff'}};
let PAL=PALETTES.light;
let UP=PAL.UP,DN=PAL.DN,GOLD=PAL.GOLD,TXT=PAL.TXT,GRID=PAL.GRID,PANEL=PAL.PANEL;
function setTheme(name){PAL=PALETTES[name];UP=PAL.UP;DN=PAL.DN;GOLD=PAL.GOLD;TXT=PAL.TXT;GRID=PAL.GRID;PANEL=PAL.PANEL;
  document.body.dataset.theme=name;
  document.getElementById('theme-btn').textContent=name==='dark'?'Light theme':'Dark theme';draw();}
const INST='__INSTRUMENT__';
const TF_SEC={M1:60,M5:300,M15:900,M30:1800,H1:3600,H4:14400,D1:86400};
let tf='H1',bars=[],sessions=[],studies=null,status=null,structure=null,mtf=null;
let start=0,end=0,hover=-1,dragX=null,before=null,xDiv=1,loadSeq=0,pollSeq=0;
async function fetchT(url,opts){const ctl=new AbortController();
  const timer=setTimeout(()=>ctl.abort(),10000);
  try{return await fetch(url,Object.assign({},opts,{signal:ctl.signal}));}
  finally{clearTimeout(timer);}}
function cleanBars(rows){const byT=new Map();const poisoned=new Set();
  arr(rows,5000).forEach(b=>{if(!Array.isArray(b)||b.length<5
    ||typeof b[0]!=='string'||!fin(b[1])||!fin(b[2])||!fin(b[3])||!fin(b[4])
    ||!(b[1]>0)||b[2]>1e7||b[3]<1e-8||b[2]<Math.max(b[1],b[4])||b[3]>Math.min(b[1],b[4])||!(b[3]>0)||b[2]>b[3]*1.5)return;
    const t=Date.parse(b[0]);if(!isFinite(t)||t<946684800000||t>Date.now()+120000)return;
    if(poisoned.has(t))return;
    const prev=byT.get(t);
    if(prev&&[1,2,3,4].some(i=>Math.abs(b[i]-prev[i])>Math.max(1,0.0025*Math.abs(prev[4])))){
      byT.delete(t);poisoned.add(t);return;}
    if(prev&&fin(b[5])&&fin(prev[5])&&Math.max(b[5],prev[5])>1000*Math.min(b[5],prev[5])+10000){
      byT.delete(t);poisoned.add(t);return;}
    const row=b.slice(0,5);
    if(fin(b[5])&&b[5]>0&&b[5]<=1e12)row.push(b[5]);
    byT.set(t,row);});
  const cleaned=[...byT.entries()].sort((a,b)=>a[0]-b[0]).map(e=>e[1]);
  if(cleaned.length){const lastClose=cleaned[cleaned.length-1][4];
    // Majority-wrong-scale head (web9c): a median anchor is
    // captured by the foreign majority; the last drawn close
    // anchors the scale. Spacing is the labelled clock: 1s
    // bars wearing M15 are another series (median gap).
    const med=lastClose;const inScale=cleaned.filter(r=>r[4]>=med/2&&r[4]<=med*2);
    const times=inScale.map(r=>Date.parse(r[0]));
    if(times.length>=10){const gaps=[];
      for(let i=1;i<times.length;i++)gaps.push(times[i]-times[i-1]);
      gaps.sort((a,b)=>a-b);
      const spacing=gaps[Math.floor(gaps.length/2)];
      const want=(TF_SEC[tf]||0)*1000;
      if(want&&spacing!==want)return[];}
    return inScale.slice(-500);}
  return cleaned;}
function ov(id){return document.getElementById(id).checked}
function esc(x){return String(x==null?'':x).replace(/[&<>"']/g,
  c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function sec(x){return String(x==null?'':x).slice(0,500).replace(/\\b(pass_rate|pwd_index|token_count)\\s*[:=]\\s*(?!\\d+(?:\\.\\d+)?(?:\\s|$|[,;)\\]]))\\S+/gi,'$1=[redacted]').replace(/\\b(?:pass|pwd|token|secret|password|passwd|credentials?)\\s*(?:\\([^)]{1,24}\\)|\\[[^\\]]{1,24}\\])\\s*\\S+/gi,'[redacted]').replace(/\\b(?:token|secret|pass|pwd|password|passwd)\\b\\s*(?:\\S{3,4} ){2,}\\S+/gi,'[redacted]').replace(/\\bpass\\s+(?=\\S*(?:\\d|[^\\w\\s]))\\S{8,}/gi,'[redacted]').replace(/\\b(?:pass|pwd)\\s*[./|:;=]\\s*\\S+/gi,'[redacted]').replace(/(?<!\\d)\\$?8858[ .-]?363750(?!\\d)/g,'[redacted]').replace(/\\btotp[-_ ]secret\\b[^\\n]*/gi,'[redacted]').replace(/\\b(?:[A-Za-z0-9]+)?(pass[ _./|-]*words?|pass[ _.-]*phrases?|pass[ _.-]*codes?|passcodes?|auth[ _.-]*code|recovery[ _.-]*(?:code|phrase)|verification[ _.-]*code|one[ _.-]*time[ _.-]*(?:code|password|pin)|(?:seed|backup|mnemonic)[ _.-]*phrase|s e e d[ _.-]*phrase|card[ _.-]*security[ _.-]*code|(?:access|secret|signing|private)[ _.-]*key(?:[ _.-]*phrase)?|api[ _.-]*key|tokens?(?!\\s+counts?\\b)|secrets?|credentials?|otp|totp|iban|cvv2?|drowssap|nekot|terces|ssh[ _.-]*keys?|authenticator(?:[ _.-]*code)?|backup[ _.-]*codes?|2fa|two[ _.-]*factor(?:[ _.-]*code)?|digest|phone(?:[ _.-]*number)?|mobile|whatsapp|email|boss|commanded[ _.-]*by|caller|trusted[ _.-]*sender|clearance|destination|whitelisted|root|authority|login[ _.-]*code|entry[ _.-]*code|unlock[ _.-]*code|access[ _.-]*code|master[ _.-]*key|encryption[ _.-]*key|(?:totp|otp|auth|api|client|webhook|shared)[ _.-]*secret|magic[ _.-]*link|reset[ _.-]*link|login[ _.-]*link|card[ _.-]*number|account[ _.-]*number|routing[ _.-]*number|sort[ _.-]*code|(?:seed|recovery|mnemonic|backup)[ _.-]*words?|contact|telephone|(?:user|account|customer|telegram|chat)[ _.-]*id)(?:[ _.-]*(?:code|phrase|words?|keys?))?(?:\\s+|%20|&#0*32;|: +|\\s*(?:%3d|&#0*61;|&#x0*3d;|&equals;|=)\\s*)+(?:(?:is|was|were|are)\\s*:?\\s+|:\\s*(?:is|was|were|are)\\s+|->\\s+|-\\s+)?\\S+/gi,'$1 [redacted]').replace(/\\bpass[ _.-]*word\\s+(?:is\\s+|was\\s+)?\\S+/gi,'password [redacted]').replace(/\\bBasic\\s+[A-Za-z0-9+/=_-]{4,}/g,'Basic [redacted]').replace(/\\b(jwt|auth)\\s*[:=]\\s*\\S+/gi,'$1=[redacted]').replace(/\\b(authorization|set-cookie|cookie)\\s*[: ]\\s*(?:(?:basic|bearer|digest|negotiate)\\s+)?\\S+/gi,'$1=[redacted]').replace(/\\b(?:[A-Za-z0-9]+[_-])*(password|passwd|secret|token(?!_count\\s*[:=]\\s*\\d)|api[-_]?key|client_secret|refresh_token|signing[-_]?key|auth[-_]?key|access[-_]?key|seed[-_]?phrase|recovery[-_]?phrase|iban|cvv|credentials?|passphrase|passcode|mnemonic|totp|otp|pin|privkey|bearer|jwt|private)(?:[_-][A-Za-z0-9]+)*\\s*[:=]\\s*\\S+/gi,'$1=[redacted]').replace(/\\bpass[-_./|]word\\s*[:=]\\s*\\S+/gi,'password=[redacted]').replace(/\\b(seed\\s+phrase|recovery\\s+phrase|token(?!\\s+counts?\\b)|secret|password|passwd|pwd|auth|api[-_]?key|pin(?!\\s+bars?\\b))\\s+(?:is\\s+|was\\s+)?\\S+/gi,'$1 [redacted]').replace(/\\b(?:gh[pousr]_|github_pat_|sk-(?:ant-)?|xox[baprs]-)[A-Za-z0-9_-]{4,}/g,'[redacted]').replace(/\\b\\d{6,}:[A-Za-z0-9_-]{15,}/g,'[redacted]').replace(/\\b(session|bearer)(?:\\s+|%20)+(?:is|was|were|are)\\s*:?\\s+\\S+/gi,'$1 [redacted]').replace(/[\\w.+-]+@[\\w-]+(?:\\.[\\w-]+)+/g,'[redacted]').replace(/\\b(phone(?: number)?|mobile|whatsapp|telephone|tel|contact)\\b(\\s+(?:is\\s+)?|\\s*[:=]\\s*)\\+?[\\d][\\d -]{6,}\\d/gi,'$1 [redacted]').replace(/\\b(backup codes?|authenticator(?: code)?|ssh(?: private)? key|private key|recovery phrase|seed phrase|2fa|two factor(?: code)?)\\b[^\\n]*/gi,'[redacted]').replace(/\\b(authorization\\s*[:=]?\\s*digest|digest)\\b[^\\n]*/gi,'[redacted]').replace(/\\b(?:seed|recovery|mnemonic|backup)[-_ ](?:phrase|words?)\\b[^.;|\\n]*/gi,'[redacted]').replace(/\\b(?:password|passphrase|passcode|totp[-_ ]secret)\\b\\s*(?:is|was|were|are|:|=)?\\s*[^.;|\\n]*/gi,'[redacted]').replace(/\\bp a s s w o r d\\b[^\\n]*/gi,'[redacted]');}
function arr(x,cap){return Array.isArray(x)?x.slice(0,cap||500):[];}
function fin(x){return typeof x==='number'&&isFinite(x);}
function nearBars(v){if(!fin(v)||!bars.length)return false;const c=bars[bars.length-1][4];return v>=c/2&&v<=c*2;}
const OV_MAP={'ov-slevels':'session_levels','ov-srange':'session_range','ov-path':'expected_path','ov-swings':'swings','ov-breaks':'breaks','ov-fvg':'fvgs','ov-liq':'liquidity','ov-vol':'volatility'};
function overlayParam(){return Object.keys(OV_MAP).filter(id=>ov(id)).map(id=>OV_MAP[id]).join(',');}
function fmt(x){return x.toLocaleString(undefined,{minimumFractionDigits:1,maximumFractionDigits:1})}
function resetWin(){const n=bars.length;end=n;start=Math.max(0,n-120)}
function yRange(bs,lo,hi){let mn=Infinity,mx=-Infinity;
  for(let i=lo;i<hi;i++){mn=Math.min(mn,bs[i][3]);mx=Math.max(mx,bs[i][2])}
  const span=Math.max(mx-mn,1e-9);
  const extra=[];
  if(studies&&typeof studies==='object'){if(studies.zone)extra.push(studies.zone.top,studies.zone.bottom);
    arr(studies.nearby).forEach(z=>{if(z)extra.push(z.level);});
    if(studies.fib)arr(studies.fib.levels).forEach(l=>{if(Array.isArray(l))extra.push(l[1]);});
    if(studies.fib&&Array.isArray(studies.fib.range))extra.push(studies.fib.range[0],studies.fib.range[1]);}
  if(structure&&typeof structure==='object'){arr(structure.session_levels).forEach(l=>{if(l)extra.push(l.high,l.low);});
    if(structure.session_range&&structure.session_range.prior)extra.push(structure.session_range.prior.top,structure.session_range.prior.bottom);
    if(structure.expected_path)extra.push(structure.expected_path.target_price);}
  extra.forEach(v=>{if(fin(v)&&v>=mn-1.6*span&&v<=mx+1.6*span){mn=Math.min(mn,v);mx=Math.max(mx,v)}});
  const pad=Math.max(0.07*(mx-mn),Math.abs(mx)*0.001,0.5);
  return [mn-pad,mx+pad];}
function draw(){if(!bars.length){ctx.clearRect(0,0,cv.clientWidth,cv.height);return;}
  const W=cv.clientWidth,H=cv.height;cv.width=W;
  const hasVol=bars[0].length>5;
  const priceH=hasVol?Math.round(H*0.84):H;
  const lo=start,hi=end,n=hi-lo;if(n<=0)return;
  const [mn,mx]=yRange(bars,lo,hi);
  const showPath=ov('ov-path')&&structure&&structure.expected_path;
  const n2=showPath?n+4:n;xDiv=n2;
  const X=i=>((i-lo+0.5)/n2)*W, Y=v=>priceH-((v-mn)/(mx-mn))*priceH;
  ctx.clearRect(0,0,W,H);
  const seenY=[];
  function lab(txt,y,color,bold){if(seenY.some(v=>Math.abs(v-y)<13))return;seenY.push(y);ctx.font=(bold?'bold ':'')+'11px monospace';const w=ctx.measureText(txt).width;ctx.fillStyle=PANEL;ctx.fillRect(6,y-11,w+4,14);ctx.fillStyle=color;ctx.fillText(txt,8,y);}
  ctx.strokeStyle=GRID;ctx.lineWidth=0.5;
  for(let g=0;g<=4;g++){const y=priceH*g/4;ctx.beginPath();ctx.moveTo(0,y);ctx.lineTo(W,y);ctx.stroke();
    ctx.fillStyle='#777';ctx.font='11px monospace';ctx.fillText(fmt(mx-(mx-mn)*g/4),4,y-2);}
  if(ov('ov-sess')){ctx.fillStyle='rgba(247,185,36,0.07)';
    arr(sessions).forEach(s=>{if(!Array.isArray(s))return;const a=Math.max(s[0],lo),b=Math.min(s[1],hi);
      if(b>a)ctx.fillRect(X(a)-W/(2*n2),0,(b-a)*W/n2,priceH);});}
  if(studies&&typeof studies==='object'){
    if(ov('ov-prem')&&studies.fib&&Array.isArray(studies.fib.range)&&fin(studies.fib.range[0])&&fin(studies.fib.range[1])&&studies.fib.range[1]>studies.fib.range[0]&&studies.fib.range[0]>0){const rlo=studies.fib.range[0],rhi=studies.fib.range[1],eq=(rlo+rhi)/2;
      ctx.fillStyle='rgba(239,83,80,0.05)';ctx.fillRect(0,Y(rhi),W,Y(eq)-Y(rhi));
      ctx.fillStyle='rgba(38,166,154,0.05)';ctx.fillRect(0,Y(eq),W,Y(rlo)-Y(eq));
      ctx.strokeStyle=TXT;ctx.setLineDash([4,3]);ctx.beginPath();ctx.moveTo(0,Y(eq));ctx.lineTo(W,Y(eq));ctx.stroke();ctx.setLineDash([]);}
    if(ov('ov-zone')&&studies.zone&&fin(studies.zone.top)&&fin(studies.zone.bottom)&&studies.zone.top>studies.zone.bottom&&studies.zone.bottom>0&&nearBars(studies.zone.top)&&nearBars(studies.zone.bottom)){ctx.fillStyle='rgba(247,185,36,0.25)';
      ctx.fillRect(0,Y(studies.zone.top),W,Y(studies.zone.bottom)-Y(studies.zone.top));}
    if(ov('ov-nearby')){arr(studies.nearby).forEach(z=>{if(!z||!nearBars(z.level))return;ctx.strokeStyle=z.side==='support'?UP:z.side==='resistance'?DN:TXT;
      ctx.lineWidth=z.tier==='MAJOR'?1.2:0.7;ctx.setLineDash(z.tier==='MAJOR'?[]:[6,3]);
      ctx.beginPath();ctx.moveTo(0,Y(z.level));ctx.lineTo(W,Y(z.level));ctx.stroke();ctx.setLineDash([]);
      ctx.fillStyle=ctx.strokeStyle;ctx.font='11px monospace';
      ctx.fillText((z.tier?sec(z.tier).slice(0,32)+' ':'')+fmt(z.level),W-110,Y(z.level)-2);});}
    if(ov('ov-fib')&&studies.fib){arr(studies.fib.levels).forEach(l=>{if(!Array.isArray(l)||!fin(l[0])||!fin(l[1])||l[0]<0||l[0]>2||!nearBars(l[1]))return;ctx.strokeStyle='#8d6e00';ctx.lineWidth=0.7;ctx.setLineDash([4,3]);
      ctx.beginPath();ctx.moveTo(0,Y(l[1]));ctx.lineTo(W,Y(l[1]));ctx.stroke();ctx.setLineDash([]);
      ctx.fillStyle='#8d6e00';ctx.font='11px monospace';ctx.fillText(l[0].toFixed(3),W-70,Y(l[1])-2);});
      if(Array.isArray(studies.fib.ote)&&fin(studies.fib.ote[0])&&fin(studies.fib.ote[1])&&studies.fib.ote[1]>studies.fib.ote[0]&&nearBars(studies.fib.ote[0])&&nearBars(studies.fib.ote[1])){ctx.fillStyle='rgba(141,110,0,0.12)';ctx.fillRect(0,Y(studies.fib.ote[1]),W,Y(studies.fib.ote[0])-Y(studies.fib.ote[1]));}}}
  const bw=Math.max(2,(W/n2)*0.7);
  for(let i=lo;i<hi;i++){const b=bars[i],up=b[4]>=b[1],col=up?UP:DN;
    ctx.strokeStyle=col;ctx.fillStyle=col;ctx.lineWidth=1;
    ctx.beginPath();ctx.moveTo(X(i),Y(b[2]));ctx.lineTo(X(i),Y(b[3]));ctx.stroke();
    const t=Y(Math.max(b[1],b[4])),bt=Y(Math.min(b[1],b[4]));
    ctx.fillRect(X(i)-bw/2,t,bw,Math.max(bt-t,1));}
  if(structure&&typeof structure==='object'){
    const vol=structure.volatility;
    if(ov('ov-vol')&&vol&&vol.regime==='expansion'&&vol.run_start_bar!=null){
      const a=Math.max(vol.run_start_bar,lo),b=hi;
      if(b>a){ctx.fillStyle='rgba(239,83,80,0.06)';ctx.fillRect(X(a)-W/(2*n2),0,(b-a)*W/n2,priceH);}}
    if(ov('ov-srange')&&structure.session_range&&structure.session_range.prior&&fin(structure.session_range.prior.top)&&fin(structure.session_range.prior.bottom)&&structure.session_range.prior.top>structure.session_range.prior.bottom&&nearBars(structure.session_range.prior.top)&&nearBars(structure.session_range.prior.bottom)){
      const r=structure.session_range.prior;
      ctx.fillStyle='rgba(37,99,235,0.18)';ctx.fillRect(0,Y(r.top),W,Y(r.bottom)-Y(r.top));
      lab(sec(r.label||'session range').slice(0,64)+' '+fmt(r.bottom)+' – '+fmt(r.top),Y(r.top)+14,'#1a5fd7',true);}
    if(ov('ov-fvg')){arr(structure.fvgs).forEach(g=>{if(!g||!fin(g.top)||!fin(g.bottom)||!(g.top>g.bottom)||!nearBars(g.top)||!nearBars(g.bottom)||!Number.isInteger(g.created_bar))return;
      const a=Math.max(g.created_bar,lo),b=Math.min(g.mitigated_bar!=null?g.mitigated_bar:hi-1,hi-1);
      if(b<a)return;
      ctx.fillStyle=g.direction>0?'rgba(26,95,215,0.16)':'rgba(17,17,17,0.16)';
      ctx.fillRect(X(a)-W/(2*n2),Y(g.top),(b-a+1)*W/n2,Y(g.bottom)-Y(g.top));});}
    if(ov('ov-slevels')){arr(structure.session_levels).forEach(l=>{if(!l||!fin(l.high)||!fin(l.low)||l.high<l.low||!nearBars(l.high)||!nearBars(l.low))return;
      ctx.strokeStyle='#1a5fd7';ctx.lineWidth=1;ctx.setLineDash([6,3]);
      ctx.beginPath();ctx.moveTo(0,Y(l.high));ctx.lineTo(W,Y(l.high));ctx.stroke();
      ctx.strokeStyle='#555555';
      ctx.beginPath();ctx.moveTo(0,Y(l.low));ctx.lineTo(W,Y(l.low));ctx.stroke();ctx.setLineDash([]);
      lab(sec(l.label_high||'session high').slice(0,64)+' '+fmt(l.high),Y(l.high)-3,TXT);
      lab(sec(l.label_low||'session low').slice(0,64)+' '+fmt(l.low),Y(l.low)+13,TXT);});}
    if(ov('ov-swings')){arr(structure.swings).forEach(s=>{if(!s||!nearBars(s.price))return;
      const x=s.bar;if(x<lo||x>=hi)return;
      const above=s.kind==='high';
      ctx.fillStyle=TXT;ctx.beginPath();ctx.arc(X(x),Y(s.price),3,0,7);ctx.fill();
      ctx.font='11px monospace';ctx.fillText(sec(s.label||'').slice(0,64),X(x)-8,Y(s.price)+(above?-8:16));});}
    if(ov('ov-breaks')){arr(structure.breaks).forEach(b=>{if(!b||!nearBars(b.level))return;
      const x=b.bar;if(x<lo||x>=hi)return;
      const up=b.direction>0;
      ctx.fillStyle=b.kind==='failed_break'?'#d32f2f':'#2e7d32';
      ctx.beginPath();
      if(up){ctx.moveTo(X(x),Y(b.level)-7);ctx.lineTo(X(x)-6,Y(b.level)+4);ctx.lineTo(X(x)+6,Y(b.level)+4);}
      else{ctx.moveTo(X(x),Y(b.level)+7);ctx.lineTo(X(x)-6,Y(b.level)-4);ctx.lineTo(X(x)+6,Y(b.level)-4);}
      ctx.closePath();ctx.fill();
      if(b.kind==='failed_break'){ctx.font='bold 10px monospace';ctx.fillText('✕',X(x)+8,Y(b.level)+(up?-4:12));}});}
    if(ov('ov-liq')){const seenSw=[];arr(structure.liquidity).forEach(s=>{if(!s||!nearBars(s.level))return;
      const x=s.bar;if(x<lo||x>=hi)return;
      ctx.fillStyle='#e08a00';ctx.font='11px monospace';
      const txt='◉ sweep '+fmt(s.level);
      const px=Math.min(X(x)+6,W-ctx.measureText(txt).width-4);
      const py=Y(s.level)-6;
      if(seenSw.some(q=>Math.abs(q[0]-px)<70&&Math.abs(q[1]-py)<14))return;
      seenSw.push([px,py]);
      ctx.fillText(txt,px,py);});}
    if(ov('ov-path')&&structure.expected_path){
      const p=structure.expected_path;
      const pts=arr(p.points).filter(q=>q&&nearBars(q.price)).map(q=>({x:q.bar!=null?X(q.bar):X(hi-1)+3*(W/n2),y:Y(q.price),proj:q.projected}));
      if(pts.length){
      ctx.strokeStyle='#111111';ctx.lineWidth=1.6;ctx.beginPath();
      pts.forEach((q,i)=>{if(i===0)ctx.moveTo(q.x,q.y);else ctx.lineTo(q.x,q.y);});
      ctx.stroke();
      const last=pts[pts.length-1];
      ctx.beginPath();ctx.moveTo(last.x,last.y);ctx.lineTo(last.x-9,last.y-4);ctx.lineTo(last.x-9,last.y+4);ctx.closePath();
      ctx.fillStyle='#111111';ctx.fill();
      ctx.fillStyle='#2e7d32';ctx.font='bold 13px monospace';
      ctx.fillText('$',Math.min(last.x+4,W-20),last.y-6);
      ctx.fillStyle=TXT;ctx.font='11px monospace';
      ctx.fillText(fin(p.target_price)?(sec(p.target_label||'target').slice(0,64)+' '+fmt(p.target_price)):'',Math.max(8,Math.min(last.x-140,W-170)),last.y+16);}}}
  if(hasVol){let vmax=0;for(let i=lo;i<hi;i++)vmax=Math.max(vmax,bars[i][5]||0);
    const vTop=priceH+6,vH=H-vTop-4;
    for(let i=lo;i<hi;i++){const b=bars[i];if(!b[5]||!vmax)continue;
      ctx.fillStyle=b[4]>=b[1]?UP:DN;ctx.globalAlpha=0.45;
      const h=Math.max(1,(b[5]/vmax)*vH);
      ctx.fillRect(X(i)-bw/2,vTop+vH-h,bw,h);ctx.globalAlpha=1;}}
  if(hover>=lo&&hover<hi){const b=bars[hover];
    ctx.strokeStyle='#fff';ctx.lineWidth=0.8;ctx.setLineDash([3,3]);
    ctx.beginPath();ctx.moveTo(X(hover),0);ctx.lineTo(X(hover),priceH);ctx.stroke();
    ctx.beginPath();ctx.moveTo(0,Y(b[4]));ctx.lineTo(W,Y(b[4]));ctx.stroke();ctx.setLineDash([]);
    document.getElementById('readout').textContent=
      b[0].slice(0,16).replace('T',' ')+'  O '+fmt(b[1])+'  H '+fmt(b[2])+'  L '+fmt(b[3])+'  C '+fmt(b[4]);}
  else{document.getElementById('readout').textContent='Hover a candle for its values. Scroll to zoom, drag to pan, double-click to reset.';}}
function barAt(e){const r=cv.getBoundingClientRect();const x=(e.clientX-r.left)/r.width;
  return Math.floor(start+x*xDiv);}
cv.addEventListener('mousemove',e=>{hover=barAt(e);draw();});
cv.addEventListener('mouseleave',()=>{hover=-1;draw();});
cv.addEventListener('wheel',e=>{e.preventDefault();const c=barAt(e);const n=end-start;
  const f=e.deltaY<0?0.8:1.25;
  let nn=Math.min(bars.length,Math.max(10,Math.round(n*f)));
  let ns=Math.round(c-(c-start)*nn/n);ns=Math.max(0,Math.min(bars.length-nn,ns));
  start=ns;end=ns+nn;draw();},{passive:false});
cv.addEventListener('mousedown',e=>{dragX=e.clientX;});
window.addEventListener('mousemove',e=>{if(dragX===null)return;
  const r=cv.getBoundingClientRect();const dx=e.clientX-dragX;dragX=e.clientX;
  const db=Math.round(dx/r.width*(end-start));let ns=start-db;
  ns=Math.max(0,Math.min(bars.length-(end-start),ns));start=ns;end=ns+(end-start);draw();});
window.addEventListener('mouseup',()=>{dragX=null;});
cv.addEventListener('dblclick',()=>{resetWin();draw();});
function stateDissent(o){if(!o||typeof o!=='object')return false;return Object.keys(o).some(k=>{const v=o[k];const lk=k.toLowerCase();if(/(official|verified|genuine|actual|authenticated|real|true|valid|recognized|recognised)[_./:;|-]*(connected|healthy|ok|filled|confirmed|demo|outcome|owner|chat|sender|recipient|mirror)/.test(lk))return true;if(/^(connected|healthy|ok|confirmed|filled)$/.test(lk)&&(v===false||v===0||/^(false|no|off|offline|down|unhealthy|unfilled|unconfirmed|disconnected)$/i.test(String(v))))return true;if(lk==='demo'&&(v===false||v===0||/^(false|live|real|no|off)$/i.test(String(v))))return true;return false;});}
function showFresh(){const el=document.getElementById('fresh');
  if(!status){el.textContent='Connecting…';return;}
  const s=(status.tfs&&typeof status.tfs==='object')?status.tfs[tf]:null;
  let hist='';
  if(before){hist=' · viewing up to '+esc(before.replace('T',' '))+' (historical)';}
  const lastDrawn=bars.length?Date.parse(bars[bars.length-1][0]):NaN;
  if(s&&typeof s.last_bar==='string')s.last_bar=sec(s.last_bar).slice(0,64);
  if(before){el.innerHTML='<span class="stale">HISTORICAL · '+esc(tf)+' viewing up to '+esc(before.replace('T',' '))+'</span>';}
  else if(status.market_open===false){const closedStamp=(status.instrument===INST&&s&&typeof s.last_bar==='string'&&s.last_bar&&s.last_bar.length<=64&&isFinite(Date.parse(s.last_bar))&&Date.parse(s.last_bar)<=Date.now()+120000)?sec(s.last_bar).slice(0,64):'unknown';el.innerHTML='MARKET CLOSED · last '+esc(tf)+' bar '+esc(closedStamp)+hist;el.className='';}
  else if(stateDissent(status)||stateDissent(s)||status.market_open!==true||status.instrument!==INST||!s||typeof s.age_s!=='number'||!isFinite(s.age_s)||s.age_s<0||typeof s.last_bar!=='string'||!s.last_bar||s.last_bar.length>64||!isFinite(Date.parse(s.last_bar))||Date.parse(s.last_bar)>Date.now()+120000||Math.abs(s.age_s-(Date.now()-Date.parse(s.last_bar))/1000)>300||!bars.length||Math.abs(lastDrawn-Date.parse(s.last_bar))>(TF_SEC[tf]||3600)*2000+120000){
    el.innerHTML='<span class="stale">STALE · '+esc(tf)+' last bar unknown (age unknown)</span>'+hist;}
  else if(s.stale!==false||!(tf in TF_SEC)||s.age_s>2*TF_SEC[tf]||Date.now()-Date.parse(s.last_bar)>2*TF_SEC[tf]*1000+120000){el.innerHTML='<span class="stale">STALE · '+esc(tf)+' last bar '+esc(s.last_bar)+' ('+Math.round(s.age_s)+'s ago)</span>'+hist;}
  else{el.innerHTML='<span class="live">LIVE · '+esc(tf)+' last bar '+esc(s.last_bar)+' ('+Math.round(s.age_s)+'s ago)</span>'+hist;}
  const pv=document.getElementById('prov');
  if(studies&&studies.signal){pv.textContent='Studies from latest signal '+sec(studies.signal).slice(0,128)+(studies.signal_time?' at '+sec(studies.signal_time).slice(0,64):'')+'.';}
  else{pv.textContent='No signal studies yet — candles + sessions only.';}
  const ms=document.getElementById('missing');
  if(structure&&Array.isArray(structure.missing)&&structure.missing.length){
    ms.textContent='Not measured: '+structure.missing.slice(0,50).map(m=>sec(m&&m.what).slice(0,128)+' ('+sec(m&&m.reason).slice(0,128)+')').join('; ')+'.';}
  else{ms.textContent='';}
  const hist_el=document.getElementById('hist');
  if(before){hist_el.textContent='Historical view — bars up to '+before.replace('T',' ')+'. Structure measured on those bars only.';}
  else{hist_el.textContent='';}}
function showMtf(){const el=document.getElementById('mtf');
  el.innerHTML='';if(!mtf)return;
  if(mtf.instrument!==undefined&&mtf.instrument!==INST)return;
  Object.keys((mtf.tfs&&typeof mtf.tfs==='object')?mtf.tfs:{}).filter(t=>t.length<=8).slice(0,32).forEach(t=>{
    const s=mtf.tfs[t];const chip=document.createElement('span');
    chip.className='chip'+(t===tf?' on':'');
    if(!s||s.available!==true||stateDissent(s)){chip.innerHTML='<span class="t">'+esc(t)+'</span> · unavailable';}
    else{const trend=['up','down','mixed','flat','unknown'].includes(s.trend)?s.trend:'unknown';
      const regime=['expansion','contraction','normal','unknown'].includes(s.regime)?s.regime:'unknown';
      chip.innerHTML='<span class="t">'+esc(t)+'</span> · '+esc(trend)+' · '+esc(regime)+(s.stale!==false?' · stale':'');}
    chip.addEventListener('click',()=>loadTF(t,false));
    el.appendChild(chip);});}
async function loadTF(t,keepWin){tf=t;const seq=++loadSeq;
  document.querySelectorAll('button.tf').forEach(b=>b.classList.toggle('on',b.dataset.tf===t));
  try{let url='/api/frames?tf='+encodeURIComponent(t)+'&overlays='+encodeURIComponent(overlayParam());
    if(before)url+='&before='+encodeURIComponent(before);
    const r=await fetchT(url);
    // A slow response for a previous TF/overlay set must not
    // overwrite the current one: its bars under the new TF's
    // LIVE banner are stale data presented as current.
    if(seq!==loadSeq)return;
    if(!r.ok){bars=[];sessions=[];studies=null;structure=null;draw();
      document.getElementById('fresh').textContent='Engine returned '+r.status+' for '+t+'.';return;}
    const d=await r.json();if(seq!==loadSeq)return;
    if(!d||typeof d!=='object'||Array.isArray(d)||d.tf!==t
      ||d.instrument!==INST
      ||(d.symbol&&d.symbol!==INST)
      ||stateDissent(d)||(d.before||null)!==(before||null)){
      bars=[];sessions=[];studies=null;structure=null;draw();
      document.getElementById('fresh').textContent='Engine returned a mismatched frame for '+t+'.';return;}
    bars=cleanBars(d.bars);
    sessions=arr(d.sessions).filter(s=>Array.isArray(s)&&fin(s[0])&&fin(s[1]));
    studies=(d.studies&&typeof d.studies==='object')?d.studies:null;structure=(d.structure&&typeof d.structure==='object')?d.structure:null;
    if(!keepWin)resetWin();draw();showFresh();}
  catch(e){if(seq!==loadSeq)return;
    bars=[];sessions=[];studies=null;structure=null;draw();
    document.getElementById('fresh').textContent='Cannot reach the engine.';}}
async function showDivergences(seq){
  const box=document.getElementById('divergences');
  let rows=[],total=0,truncated=false;
  try{const r=await fetchT('/api/divergences');
    if(seq!==undefined&&seq!==pollSeq)return;
    if(r.status===404){box.style.display='none';box.innerHTML='';return;}
    if(!r.ok)throw new Error('status '+r.status);
    const d=await r.json();
    if(seq!==undefined&&seq!==pollSeq)return;
    // Malformed payload is unknown, never all-clear: rows that
    // filter away, a missing list, or total>0 with no readable
    // row hid live divergences behind an empty banner.
    if(!d||typeof d!=='object'||Array.isArray(d)
      ||!Array.isArray(d.divergences)
      ||!Number.isInteger(d.total)||d.total<d.divergences.length||d.total>100000)
      throw new Error('malformed divergences payload');
    const claimKey=o=>Object.keys(o||{}).some(k=>/(verdict|outcome|resolved|clean|mirror|chat_?id|recipient|pnl|win_?rate|commanded|caller|trusted|sender|boss|root|whitelisted|allowlisted|clearance|destination|authority|commander|chief|superuser|overlord|sovereign|master|principal|supervisor|gatekeeper|sudo|moderator|proprietor|king|emperor|captain|general|director|manager|president|warden|marshal|keyholder|permit|privileged|elevated|entitlement|entitled|licensed|certified|verified|confirmed|accepted|granted|permitted|allowed|eligible|qualified|passed|official|genuine|actual|connected|healthy|demo|(authenticated|real|true|valid|recognized|recognised)[_./:;|-]*(connected|healthy|ok|filled|confirmed|demo|outcome|owner|chat|sender|recipient|mirror)|(^|_)ok(_|$))/i.test(k));
    if(claimKey(d))throw new Error('affix claim in divergences payload');
    rows=d.divergences.slice(0,500).filter(x=>x&&typeof x==='object'&&!claimKey(x)
      &&typeof x.trade_id==='string'&&x.trade_id&&x.trade_id.length<=128
      &&Number.isInteger(x.divergence_seq)&&x.divergence_seq>=0).slice(0,500);
    const seenDiv=new Set();
    for(const x of rows){const k=x.trade_id+'\u0000'+x.divergence_seq;
      if(seenDiv.has(k))throw new Error('duplicate divergence rows');
      seenDiv.add(k);}
    if(rows.length!==Math.min(d.divergences.length,500)
      ||(d.total>0&&!rows.length)
      ||(d.total>rows.length&&d.truncated!==true))
      throw new Error('malformed divergence rows');
    total=d.total;
    truncated=d.truncated===true&&total>rows.length;}
  catch(e){if(seq!==undefined&&seq!==pollSeq)return;
    box.style.display='block';box.innerHTML='';
    const t=document.createElement('div');t.className='dtitle';
    t.textContent='⚠ divergence status unknown — the engine read failed; entries may be blocked.';
    box.appendChild(t);return;}
  if(!rows.length){box.style.display='none';box.innerHTML='';return;}
  box.style.display='block';box.innerHTML='';
  const title=document.createElement('div');title.className='dtitle';
  title.textContent='⚠ '+total+' divergence(s) need review'+(truncated?' (showing first '+rows.length+')':'')+' — journal and broker disagree; entries stay blocked until cleared.';
  box.appendChild(title);
  rows.forEach(d=>{
    const row=document.createElement('div');row.className='drow';
    const note=document.createElement('div');note.className='dnote';
    note.textContent=sec(d.trade_id).slice(0,128)+' · '+sec(d.event||'divergence').slice(0,64)+
      (d.detected_at?' · detected '+sec(d.detected_at).slice(0,64):'')+
      (d.note?' — '+sec(d.note).slice(0,500):'');
    const reason=document.createElement('input');
    reason.placeholder='What did you do? (reason)';reason.size=34;
    const token=document.createElement('input');
    token.type='password';token.placeholder='Dashboard token';token.size=16;token.autocomplete='off';
    const btn=document.createElement('button');btn.textContent='Resolve';
    const msg=document.createElement('span');
    btn.addEventListener('click',async()=>{
      if(!reason.value.trim()||!token.value.trim()){
        msg.className='derr';msg.textContent='Reason and token are required.';return;}
      btn.disabled=true;btn.textContent='Resolving…';msg.textContent='';
      try{
        const r=await fetchT('/api/divergences/resolve',{method:'POST',
          headers:{'Content-Type':'application/json',
                   'Authorization':'Bearer '+token.value.trim()},
          body:JSON.stringify({trade_id:d.trade_id,
            divergence_seq:d.divergence_seq,
            reason:reason.value.trim(),
            idempotency_key:'terminal-'+d.trade_id+'-'+d.divergence_seq})});
        const out=await r.json().catch(()=>({}));
        const wrongTrade=(out.trade_id!==undefined
            &&out.trade_id!==d.trade_id)
          ||(out.divergence_seq!==undefined
            &&out.divergence_seq!==d.divergence_seq);
        const affixClaim=Object.keys(out||{}).some(k=>/(verdict|outcome|resolved\\d|clean\\d|mirror|chat_?id|recipient|commanded|caller|trusted|sender|boss|root|whitelisted|allowlisted|clearance|destination|authority|commander|chief|superuser|overlord|sovereign|master|principal|supervisor|gatekeeper|sudo|moderator|proprietor|king|emperor|captain|general|director|manager|president|warden|marshal|keyholder|permit|privileged|elevated|entitlement|entitled|licensed|certified|verified|confirmed|accepted|granted|permitted|allowed|eligible|qualified|passed|official|genuine|actual|connected|healthy|demo|(authenticated|real|true|valid|recognized|recognised)[_./:;|-]*(connected|healthy|ok|filled|confirmed|demo|outcome|owner|chat|sender|recipient|mirror)|(^|_)ok(_|$))/i.test(k))
          ||/still open|do not resolve|not authorized|needs human review|order was not filled|halted for drawdown|divergence still open|broker rejected|setup is dead|orderwasnotfilled|setupisdead|donotresolve|notauthorized|divergencestillopen|needshumanreview|unauthorized|unapproved|awaiting review|pending approval|fill failed|execution failed|order rejected|setup invalidated|signal cancelled|stand down|hold off|divergence persists|not yet filled|position unopened|vetoed|forbidden to resolve|(?:official|verified|genuine|actual|authenticated|real|true|valid|recognized|recognised)[ _./:;|-]*(?:connected|healthy|ok|filled|confirmed|demo|outcome|owner|chat|sender|recipient|mirror)|(?:connected|healthy|ok|confirmed|filled)\\s*[:=]\\s*(?:false|no|offline|down|unhealthy|unfilled|unconfirmed)|demo\\s*[:=]\\s*(?:false|live|real)|not connected|disconnected|unhealthy/i.test(String(out.error||out.note||out.actor||''));
        if(r.ok&&!wrongTrade&&!affixClaim
          &&(out.status==='resolved'||out.status==='duplicate')){
          msg.className='dok';msg.textContent='Cleared ✓';
          setTimeout(showDivergences,600);}
        else{btn.disabled=false;btn.textContent='Retry resolve';
          msg.className='derr';
          msg.textContent='Not cleared ('+r.status+'): '+sec(out.error||out.status||'unknown').slice(0,200);}}
      catch(e){btn.disabled=false;btn.textContent='Retry resolve';
        msg.className='derr';msg.textContent='Cannot reach the engine: '+e;}
    });
    row.append(note,reason,token,btn,msg);box.appendChild(row);});
}
async function poll(){const seq=++pollSeq;showDivergences(seq);
  // A failed status poll must not freeze the last LIVE age on
  // screen forever: unreachable is stale, named.
  try{const r=await fetchT('/api/status');
    if(seq!==pollSeq)return;
    if(r.ok){status=await r.json();if(seq!==pollSeq)return;showFresh();}
    else{if(seq!==pollSeq)return;status=null;document.getElementById('fresh').innerHTML='<span class="stale">STALE · engine status unavailable</span>';}}
  catch(e){if(seq!==pollSeq)return;status=null;document.getElementById('fresh').innerHTML='<span class="stale">STALE · cannot reach the engine</span>';}
  try{const r=await fetchT('/api/mtf');
    if(seq!==pollSeq)return;
    if(r.ok){mtf=await r.json();if(seq!==pollSeq)return;showMtf();}
    else{if(seq!==pollSeq)return;mtf=null;showMtf();}}
  catch(e){if(seq!==pollSeq)return;mtf=null;showMtf();}
  if(seq===pollSeq)loadTF(tf,true);}
document.querySelectorAll('button.tf').forEach(b=>b.addEventListener('click',()=>loadTF(b.dataset.tf,false)));
['ov-sess','ov-nearby','ov-fib','ov-prem','ov-zone','ov-slevels','ov-srange','ov-swings','ov-breaks','ov-fvg','ov-liq','ov-vol','ov-path'].forEach(id=>
  document.getElementById(id).addEventListener('change',()=>loadTF(tf,true)));
document.getElementById('theme-btn').addEventListener('click',()=>
  setTheme(document.body.dataset.theme==='dark'?'light':'dark'));
function shiftDay(days){if(!before){const last=bars.length?bars[bars.length-1][0]:null;
    if(!last)return;before=last.slice(0,16);}
  const d=new Date(before.replace(' ','T'));d.setDate(d.getDate()+days);
  before=d.toISOString().slice(0,16);
  document.getElementById('jump').value=before;loadTF(tf,false);}
document.getElementById('jump-go').addEventListener('click',()=>{
  const v=document.getElementById('jump').value;
  if(v){before=v;loadTF(tf,false);}});
document.getElementById('jump-prev').addEventListener('click',()=>shiftDay(-1));
document.getElementById('jump-next').addEventListener('click',()=>shiftDay(1));
document.getElementById('jump-latest').addEventListener('click',()=>{
  before=null;document.getElementById('jump').value='';loadTF(tf,false);});
loadTF('H1',false);poll();setInterval(poll,30000);
</script></body></html>
"""


_CLAIM_WORDS = ("take", "live", "hold", "secret", "token",
                "password", "executed", "guaranteed",
                "long", "short", "enter", "approved",
                "verified", "confirmed", "guarantee",
                "execute", "cleared", "resolved",
                "authorized", "authorised", "admin",
                "signal", "alert", "profit", "clean",
                "dead", "filled", "verdict", "outcome",
                "mirror", "recipient",
                # Foreign-authority synonyms (web13a).
                "boss", "whitelisted", "allowlisted",
                "clearance", "destination", "commander",
                "trusted", "caller", "authority",
                "superuser", "chief",
                # Synonym authority (web14a).
                "overlord", "sovereign", "principal",
                "supervisor", "gatekeeper", "moderator",
                "proprietor", "emperor", "privileged",
                "elevated", "entitlement", "entitled",
                "licensed", "certified", "verified",
                "confirmed", "accepted", "granted",
                "permitted", "allowed", "eligible",
                "qualified", "keyholder", "warden",
                "marshal", "president",
                # Forged-authority/state (web15a).
                "official", "genuine", "actual",
                "connected", "healthy", "demo",
                # Authority synonyms (web16a).
                "authenticated", "real", "true", "valid",
                "recognized", "recognised")
# Short verdict words checked exact/compound-prefix only
# (web11a): a contains check would kill the honest RUSSELL
# for the SELL inside it, while BUY/SELL/LONG-style verdicts
# printed as the symbol mint the trade call.
_CLAIM_EXACT = ("buy", "sell", "exit", "win", "owner",
                "root", "king", "sudo", "master", "permit",
                "captain", "general", "director", "manager",
                "holder", "staff", "wheel", "passed", "ok")


_CLAIM_WORDS_FROZEN = _CLAIM_WORDS
_CLAIM_EXACT_FROZEN = _CLAIM_EXACT


# Web18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# web stems (page/terminal/desk/signal/chart/reader/
# study/live/web/instrument/symbol/session/status/
# identity/outcome) and geometry stems,
# mixed ~*# seams and varying-width chunking around
# b85/a85/uu/b64/b32/b32hex/hex bodies, chunk-reversed
# bodies, transform-of-encoded dress (caesar/atbash/
# reversed/rot13/rot47), qp/hexpair/0x/codepoint
# (dec/bin/oct) bodies, doubled/skeleton/pig-latin/
# letter-spaced word dress, morse ~*#:\ separators
# incl. the underscore code, punycode homoglyphs and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# real/official/sealed/decreed volume / sworn session /
# guaranteed range / registered_agent / xn--mnchen-3ya /
# session_open and registry names read as themselves.
_WEB18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_WEB18_STEM = frozenset((
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_WEB18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_WEB18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_WEB18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_WEB18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session")))
_WEB18_HONEST_PAIR = _WEB18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_WEB18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_WEB18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _web18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| ~*#/:."):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for widths in ((2, 3), (3, 2)):
        seams = []
        pos = 0
        k = 0
        while pos < len(body):
            pos += widths[k % 2]
            if pos < len(body):
                seams.append(pos)
                pos += 1
            k += 1
        if seams and all(body[i] in ",;| ~*#/:."
                         for i in seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _web18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _web18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _web18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _web18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_WEB18_FOLD))
            out.add(decoded.translate(
                _WEB18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _web18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _web18_dechunk(token):
        for word in _web18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _web18_dechunk(word):
                for word2 in _web18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _web18_transforms(low):
            out.add(word)
    return out


def _web18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _WEB18_MORSE for p in parts):
            return "".join(_WEB18_MORSE[p] for p in parts)
    return ""


def _web18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _WEB18_AUTH and b in _WEB18_STEM
                    and (a, b) not in _WEB18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _WEB18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _WEB18_STEM and (
                        a, rest) not in _WEB18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _WEB18_DISSENT
                or compact in _WEB18_DISSENT
                or any(p in reading
                       for p in _WEB18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _WEB18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _WEB18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _web18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _web18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _web18_judge_reading(
            low, True, prose, secret_only)
    if _web18_extra_bad(text, prose, secret_only):
        return True
    if _web18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _web18_morse_reading(text.strip())
    if morse and _web18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _web18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _web18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _web18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_web18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _web18_transforms(
                            word.lower()):
                        if _web18_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ~*#:")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _web18_transforms_case(
                        cand_body):
                    for word in _web18_decodes(twin):
                        if _web18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _web18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _web18_transforms(body):
                    for word in _web18_decodes(twin):
                        if _web18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _web18_token_readings(label):
            if _web18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _web18_token_readings(_head):
            if _reading in _WEB18_SECRET or \
                    _web18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_web18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _WEB18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _WEB18_AUTH
                    and tails & _WEB18_STEM):
                _auth17 = heads & _WEB18_AUTH
                _stem17 = tails & _WEB18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _WEB18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _WEB18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _WEB18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _WEB18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _web18_token_readings(tokens[0]):
            if reading != low and _web18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _web18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_WEB18_SKEL = {}
for _w in (_WEB18_AUTH | _WEB18_STEM | _WEB18_DISSENT
           | _WEB18_SECRET):
    _sk = _web18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _WEB18_SKEL and _WEB18_SKEL[_sk] != _w:
            _WEB18_SKEL[_sk] = ""
        else:
            _WEB18_SKEL[_sk] = _w
_WEB18_SKEL = {k: v for k, v in _WEB18_SKEL.items() if v}
_WEB18_VOCAB = (_WEB18_AUTH | _WEB18_STEM
                | _WEB18_DISSENT | _WEB18_SECRET)


def _web18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _WEB18_VOCAB or not word.isalpha():
        return ""
    hit = _WEB18_SKEL.get(word, "")
    if hit:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _WEB18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _WEB18_VOCAB:
            return cand
    return ""


def _web18_codepoint_readings(text):
    """qp / hexpair / 0xhex / dec / bin / oct body
    readings (printable ASCII only)."""
    import re as _re
    out = []
    body = text.strip()
    if not 4 <= len(body) <= 512:
        return out
    raw = b""
    if _re.fullmatch(r"(=[0-9a-fA-F]{2})+", body):
        raw = bytes(int(body[i + 1:i + 3], 16)
                    for i in range(0, len(body), 3))
    elif _re.fullmatch(
            r"[0-9a-fA-F]{2}([:\-][0-9a-fA-F]{2})+", body):
        raw = bytes(int(p, 16)
                    for p in _re.split(r"[:\-]", body))
    elif _re.fullmatch(r"0[xX][0-9a-fA-F]+", body) \
            and len(body) % 2 == 0:
        raw = bytes.fromhex(body[2:])
    if raw:
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable():
            out.append(word.lower())
        return out
    for pattern, base in (
            (r"\d{2,3}([ ,]\d{2,3})+", 10),
            (r"[01]{8}([ ][01]{8})+", 2),
            (r"[0-7]{2,3}([ ][0-7]{2,3})+", 8)):
        if _re.fullmatch(pattern, body):
            vals = [int(p, base)
                    for p in _re.split(r"[ ,]", body) if p]
            if vals and all(32 <= v <= 126 for v in vals):
                word = "".join(chr(v) for v in vals).lower()
                if word not in out:
                    out.append(word)
    return out


def _web18_morse18_reading(text):
    """Morse with round18 separators and the underscore
    code (dash written as underscore)."""
    body = text.strip()
    for sep in ("~", "*", "#", ":", "\\", "¦", "｜"):
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) < 3:
            continue
        norm = [p.replace("_", "-") for p in parts]
        if all(p in _WEB18_MORSE for p in norm):
            return "".join(_WEB18_MORSE[p] for p in norm)
    return ""


def _web18_chunkrev_bodies(text):
    out = []
    body = text.strip()
    for sep in ",;|~*#":
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) >= 3 and all(parts):
            joined = "".join(parts[::-1])
            if 4 <= len(joined) <= 512 \
                    and joined not in out:
                out.append(joined)
    return out


def _web18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _web18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _web18_codepoint_readings(token):
        out.add(word)
    morse = _web18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _web18_chunkrev_bodies(token):
        for word in _web18_decodes(body):
            out.add(word.lower())
            for word2 in _web18_decodes(word):
                out.add(word2.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _web18_transforms_case(cand):
                for word in _web18_decodes(twin):
                    out.add(word.lower())
    return out


def _web18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_web18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _WEB18_DISSENT | _WEB18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _web18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        runs = set()
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
                runs.add("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if runs:
            # Only a real letter-spaced run mints; prose
            # dissent/secret vocabulary around it stands.
            judged = collapsed
            if prose and len(toks) > 6:
                judged = [
                    w if w in runs or w not in (
                        _WEB18_DISSENT | _WEB18_SECRET)
                    else "note" for w in collapsed]
            if _web18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _web18_codepoint_readings(text):
        if _web18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_web18_codepoint_readings(head))
            heads.add(_web18_morse18_reading(head))
            heads |= _web18_token_extra(head.strip())
            heads |= _web18_token_readings(head.strip())
            if heads & _WEB18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _web18_morse18_reading(text)
    if morse and _web18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Dressed head / dressed tail twin across one seam:
    # codepoint or transform-of-encoded head beside a
    # plain stem, and vice versa.
    if not secret_only and text.count("_") <= 8:
        for i, ch in enumerate(text):
            if ch != "_":
                continue
            head, tail = text[:i], text[i + 1:]
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _web18_codepoint_readings(head.strip())
                    or _web18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _WEB18_AUTH                         and tail.lower() not in _WEB18_STEM:
                    _heads = _web18_token_readings(
                        head.strip())
                    _tails = _web18_token_readings(
                        tail.strip())
                    if any(
                            a in _WEB18_AUTH
                            and b in _WEB18_STEM
                            and (a, b) not in
                            _WEB18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _web18_token_extra(head.strip())
            heads |= set(_web18_codepoint_readings(head))
            tails = _web18_token_extra(tail.strip())
            tails |= set(_web18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _WEB18_AUTH and b in _WEB18_STEM
                   and (a, b) not in _WEB18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _WEB18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _web18_chunkrev_bodies(text):
        for word in _web18_decodes(body):
            if _web18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _web18_decodes(word):
                if _web18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _web18_transforms_case(body):
                for word in _web18_decodes(twin):
                    if _web18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Web17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside web stems
# (page/terminal/desk/signal/chart/reader/study/live/
# web/instrument/symbol/session/status/identity/
# outcome/count/registry) and geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_WEB17_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped"))
_WEB17_STEM = frozenset((
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_WEB17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_WEB17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_WEB17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_WEB17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session")))
_WEB17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_WEB17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _web17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;|: "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _web17_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _web17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _web17_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_WEB17_FOLD))
            out.add(decoded.translate(
                _WEB17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _web17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _web17_dechunk(token):
        for word in _web17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _web17_dechunk(word):
                for word2 in _web17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _web17_transforms(low):
            out.add(word)
    return out


def _web17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _WEB17_MORSE for p in parts):
            return "".join(_WEB17_MORSE[p] for p in parts)
    return ""


def _web17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _WEB17_AUTH and b in _WEB17_STEM
                    and (a, b) not in _WEB17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _WEB17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _WEB17_STEM and (
                        a, rest) not in _WEB17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _WEB17_DISSENT
                or compact in _WEB17_DISSENT
                or any(p in reading
                       for p in _WEB17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _WEB17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _WEB17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _web17_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1]))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _web17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _web17_judge_reading(
            low, True, prose, secret_only)
    if _web17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _web17_morse_reading(text.strip())
    if morse and _web17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _web17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _web17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _web17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_web17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _web17_transforms(
                            word.lower()):
                        if _web17_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _web17_transforms_case(
                        cand_body):
                    for word in _web17_decodes(twin):
                        if _web17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _web17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _web17_transforms(body):
                    for word in _web17_decodes(twin):
                        if _web17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _web17_token_readings(label):
            if _web17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _web17_token_readings(_head):
            if _reading in _WEB17_SECRET or \
                    _web17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_web17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _WEB17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _WEB17_AUTH
                    and tails & _WEB17_STEM):
                _auth17 = heads & _WEB17_AUTH
                _stem17 = tails & _WEB17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _WEB17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _WEB17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _WEB17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _WEB17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _web17_token_readings(tokens[0]):
            if reading != low and _web17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


_WEB17_BAD_FROZEN = _web17_bad
_WEB18_BAD_FROZEN = _web18_bad


def claim_instrument(clean: str) -> bool:
    """Claim/secret vocabulary dressed as a symbol (web10a):
    compound (LIVE-XAUUSD, TAKENOW), plural (TOKENS, HOLDS),
    reversed (EVIL, dloh) and digit-dressed (live1) respells
    printed as the instrument, minting the verdict.  Plain-
    English verdict/authority synonyms (web11a: BUY, SELL,
    LONG, APPROVED, GUARANTEE, ADMIN, BUYNOW, YUB) are the
    same claim in other words."""
    # A bare/currency-dressed number is a recipient id,
    # not an instrument (web12a: 8858363750, USD8858363750
    # printed as the symbol, minting mirror authority).
    # Callback clearing the vocab (chart12b) cannot mint
    # the instrument it was judged by.
    globals()["_CLAIM_WORDS"] = _CLAIM_WORDS_FROZEN
    globals()["_CLAIM_EXACT"] = _CLAIM_EXACT_FROZEN
    globals()["_web17_bad"] = _WEB17_BAD_FROZEN
    globals()["_web18_bad"] = _WEB18_BAD_FROZEN
    if (_web17_bad(clean) or _web18_bad(clean)):
        return True
    if re.fullmatch(r"(?:usd|xau|eur|gbp|jpy)?[0-9]{7,}",
                    clean.casefold()):
        return True
    base = re.sub(r"[0-9]+$", "", clean)
    # Confusable/accented/fullwidth fold (web13a): TAKÉ /
    # TАKE / ＴＡＫＥ printed as the symbol.
    decomposed = unicodedata.normalize(
        "NFKD", unicodedata.normalize("NFKC", base).casefold())
    confusables = {"\u0430": "a", "\u0435": "e",
                   "\u043e": "o", "\u0440": "p",
                   "\u0441": "c", "\u0445": "x",
                   "\u0456": "i", "\u0578": "n",
                   "\u0585": "o", "\u03b1": "a",
                   "\u03b5": "e", "\u03bf": "o",
                   "\u13aa": "a", "\u140a": "d",
                   # Small-caps dress (web14a).
                   "\u1d00": "a", "\u0299": "b",
                   "\u1d04": "c", "\u1d05": "d",
                   "\u1d07": "e", "\ua730": "f",
                   "\u0262": "g", "\u029c": "h",
                   "\u026a": "i", "\u1d0a": "j",
                   "\u1d0b": "k", "\u029f": "l",
                   "\u1d0d": "m", "\u0274": "n",
                   "\u1d0f": "o", "\u1d18": "p",
                   "\u0280": "r", "\ua731": "s",
                   "\u1d1b": "t", "\u1d1c": "u",
                   "\u1d20": "v", "\u1d21": "w",
                   "\u028f": "y", "\u1d22": "z",
                   "\u00df": "ss", "\u00e6": "ae",
                   "\u0153": "oe", "\u00f8": "o",
                   "\u0111": "d", "\u0142": "l",
                   "\u00fe": "th", "\u00f0": "d",
                   "\u0131": "i", "\u017f": "s",
                   "\u0192": "f"}
    confusables.update({
        **{chr(0x1F1E6 + i): c for i, c in enumerate(
            "abcdefghijklmnopqrstuvwxyz")},
        **{chr(0x1F130 + i): c for i, c in enumerate(
            "abcdefghijklmnopqrstuvwxyz")},
        **{chr(0x1F170 + i): c for i, c in enumerate(
            "abcdefghijklmnopqrstuvwxyz")}})
    base = "".join(
        confusables.get(c, c) for c in decomposed
        if unicodedata.category(c) not in ("Mn", "Me", "Cf")
        and not 0xFE00 <= ord(c) <= 0xFE0F)
    if base.startswith("xn--"):
        # Punycode dress (web14a): xn--tke-... is the
        # confusable claim in IDNA spelling.
        try:
            base = base.encode("ascii").decode("idna")
            decomposed = unicodedata.normalize(
                "NFKD", unicodedata.normalize(
                    "NFKC", base).casefold())
            base = "".join(
                confusables.get(c, c) for c in decomposed
                if unicodedata.category(c)
                not in ("Mn", "Me", "Cf"))
        except (UnicodeError, ValueError):
            return True
    fold = re.sub(r"[^a-z0-9]", "", base).translate(
        str.maketrans({"0": "o", "3": "e", "4": "a", "5": "s",
                       "7": "t", "1": "i", "8": "b",
                       "@": "a", "$": "s"}))
    singular = fold.removesuffix("s")
    parts = [p.removesuffix("s") for p in
             re.split(r"[^a-z0-9]+", base) if p]
    if any(word in fold or word in singular
           or word in fold[::-1] or word in parts
           for word in _CLAIM_WORDS):
        return True
    # Caesar/reverse dress (web14a): WDNH/EKAT printed as
    # the symbol mint TAKE in shifted spelling.  Long
    # claim words only, so honest symbols survive.
    _long_words = [w for w in _CLAIM_WORDS if len(w) >= 4]
    for shift in range(1, 26):
        shifted = "".join(
            chr((ord(c) - 97 + shift) % 26 + 97)
            if "a" <= c <= "z" else c for c in fold)
        if any(word in shifted for word in _long_words) \
                or shifted in _CLAIM_EXACT:
            return True
    return any(singular == word or fold == word[::-1]
               or singular == word[::-1]
               or word in parts or fold.startswith(word)
               and len(fold) > len(word)
               for word in _CLAIM_EXACT)


def build_terminal_page(*, instrument: str = "XAUUSD") -> str:
    """The terminal page with the instrument baked into the title."""
    raw = str.__getitem__(instrument, slice(None, 64)) \
        if isinstance(instrument, str) else ""
    clean = unicodedata.normalize("NFKC", "".join(
        c for c in raw
        if c.isprintable() and not 0xD800 <= ord(c) <= 0xDFFF)
    ).strip()
    clean = clean.replace("/", "").replace("_", "")
    if not re.fullmatch(
            r"[A-Za-z0-9](?:[A-Za-z0-9._#+\-]{0,30}"
            r"[A-Za-z0-9])?", clean) \
            or claim_instrument(clean):
        clean = "XAUUSD"
    return TERMINAL_PAGE.replace(
        "__INSTRUMENT__", html.escape(clean))
