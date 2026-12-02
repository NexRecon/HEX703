"""The settings page's look (#114): one inline stylesheet and the HEX703 mark, no assets."""

# "Cinematic" (#186): near-black stage, soft white glows, light type, white accents; colour only
# for status. No fonts, images or scripts are loaded (the CSP allows inline styles only).
CSS = """
:root{--bg:#070707;--stage:#0b0b0b;--surface:#121212;--surface2:#181818;--glass:rgba(255,255,255,.035);
--border:rgba(255,255,255,.1);--text:#f2f2f2;--muted:#9a9a9a;--accent:#f2f2f2;--accent-ink:#0b0b0b;
--danger:#f87171;--ok:#4ade80;--warn:#fbbf24;--sev-critical:#f87171;--sev-high:#fb923c;--sev-medium:#7cc4ff;
--radius:18px;--glow:rgba(255,255,255,.09);--shadow:0 20px 60px rgba(0,0,0,.45)}
@media (prefers-color-scheme: light){:root{--bg:#ececee;--stage:#f7f7f8;--surface:#fff;--surface2:#f1f1f3;
--glass:#fff;--border:#dedee3;--text:#0b0b0d;--muted:#55555e;--accent:#0b0b0d;--accent-ink:#fff;
--ok:#15803d;--warn:#a16207;--danger:#b91c1c;--sev-medium:#1d6fb8;--glow:rgba(0,0,0,.05);
--shadow:0 12px 40px rgba(0,0,0,.06)}}
*{box-sizing:border-box}
html,body{margin:0;background:var(--bg);color:var(--text);
font:15px/1.5 Inter,system-ui,-apple-system,"Segoe UI",Roboto,"Noto Sans","Noto Naskh Arabic",sans-serif}
body{min-height:100vh;background:radial-gradient(60% 50% at 15% 0%,var(--glow),transparent 70%) fixed,var(--bg)}
a{color:var(--accent);text-decoration:underline;text-underline-offset:3px;
text-decoration-color:color-mix(in srgb,var(--accent) 40%,transparent)} a:hover{text-decoration-color:currentColor}
.top{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:16px 24px;flex-wrap:wrap}
.brand{display:flex;align-items:center;gap:10px;font-weight:700;letter-spacing:.3px}
.brand svg{width:28px;height:28px} .brand small{color:var(--muted);font-weight:500}
.top .side{display:flex;align-items:center;gap:14px;color:var(--muted);font-size:14px}
.top form{margin:0} .top .side a{text-decoration:none}
main{max-width:1100px;margin:0 auto 24px;padding:40px 40px 48px;border:1px solid var(--border);border-radius:24px;
background:radial-gradient(70% 60% at 20% 0%,var(--glow),transparent 65%),var(--stage);box-shadow:var(--shadow)}
@media (max-width:1140px){main{margin-inline:16px}} @media (max-width:640px){main{padding:24px 16px;border-radius:18px}}
h1{font-size:40px;font-weight:300;letter-spacing:-.035em;line-height:1.1;margin:0 0 6px}
h2{font-size:18px;font-weight:500;letter-spacing:-.01em;margin:0 0 12px}
.lead{color:var(--muted);margin:0 0 20px}
.card{background:var(--glass);border:1px solid var(--border);border-radius:var(--radius);padding:20px}
.stack>*+*{margin-top:12px}
label.field,span.field{display:block;font-size:13px;color:var(--muted);margin-bottom:6px}
input[type=text],input[type=email],input[type=password],input[type=number],input[type=date],input[type=time],select{width:100%;padding:10px 12px;
background:var(--surface2);color:var(--text);border:1px solid var(--border);border-radius:12px;
font:inherit;outline:none}
input:focus-visible,select:focus-visible,button:focus-visible,.chip input:focus-visible+span{
outline:2px solid var(--accent);outline-offset:2px}
button{font:inherit;font-weight:500;border-radius:999px;padding:10px 18px;cursor:pointer;
border:1px solid transparent}
.btn{background:var(--accent);color:var(--accent-ink)} .btn:hover{opacity:.85}
.btn-ghost{background:transparent;color:var(--muted);border-color:var(--border);padding:6px 12px}
.btn-ghost:hover{color:var(--text)}
.btn-danger{background:transparent;color:var(--danger);border-color:color-mix(in srgb,var(--danger) 45%,transparent)}
.btn-danger:hover{background:color-mix(in srgb,var(--danger) 12%,transparent)}
.login{min-height:calc(100vh - 90px);display:grid;place-items:center;padding:24px 16px}
.login .card{width:100%;max-width:440px}
.login .mark{display:flex;justify-content:center;margin-bottom:8px} .login .mark svg{width:48px;height:48px}
.login h1{text-align:center;font-size:28px} .login .lead{text-align:center}
.login button{width:100%;margin-top:16px}
.login details{margin-top:12px} .login summary{cursor:pointer;color:var(--muted);font-size:13px}
.note{font-size:12px;color:var(--muted);margin-top:14px;text-align:center}
.msg,.err{padding:12px 14px;border-radius:8px;margin:0 0 16px;border:1px solid}
.msg{background:color-mix(in srgb,var(--ok) 12%,transparent);border-color:color-mix(in srgb,var(--ok) 40%,transparent)}
.err{background:color-mix(in srgb,var(--danger) 12%,transparent);border-color:color-mix(in srgb,var(--danger) 40%,transparent)}
.add{display:grid;grid-template-columns:180px 1fr auto;gap:10px;align-items:end}
@media (max-width:640px){.add{grid-template-columns:1fr}}
.list-head{display:flex;align-items:baseline;justify-content:space-between;margin:28px 0 12px}
.term{display:grid;gap:14px}
.term-head{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.term-value{font-weight:700;font-size:16px;word-break:break-all}
.badge{font-size:12px;font-weight:600;padding:3px 9px;border-radius:999px;border:1px solid var(--border);
color:var(--muted);background:var(--surface2)}
.sev{color:#fff;border:0} .sev-critical{background:var(--sev-critical)} .sev-high{background:var(--sev-high);color:#1b1206}
.sev-medium{background:color-mix(in srgb,var(--sev-medium) 22%,transparent);color:var(--sev-medium)}
.tags{display:flex;gap:6px;flex-wrap:wrap}
.rules{display:grid;grid-template-columns:1fr 170px 130px auto;gap:12px;align-items:end}
@media (max-width:800px){.rules{grid-template-columns:1fr 1fr}}
.chips{display:flex;gap:8px;flex-wrap:wrap}
.chip{position:relative} .chip input{position:absolute;opacity:0;width:1px;height:1px}
.chip span{display:inline-block;padding:7px 14px;border-radius:999px;border:1px solid var(--border);
background:var(--surface2);color:var(--muted);font-size:14px;cursor:pointer;user-select:none}
.chip input:checked+span{background:color-mix(in srgb,var(--accent) 18%,transparent);
border-color:var(--accent);color:var(--text)}
.chip input:checked+span::before{content:"\\2713  ";color:var(--accent);font-weight:700}
.unwatch{margin:0;margin-inline-start:auto}
.small{padding:5px 12px;font-size:13px}
.empty{text-align:center;color:var(--muted);padding:40px 16px}
.hint{font-size:13px;color:var(--muted)}
.tabs{display:flex;gap:8px;flex-wrap:wrap;margin-inline-end:auto;margin-inline-start:24px}
.pill{display:flex;gap:2px;flex-wrap:wrap;padding:4px;border:1px solid var(--border);border-radius:22px;background:var(--glass)}
.tabs a{color:var(--muted);padding:7px 14px;border-radius:999px;font-weight:500;font-size:14px}
.tabs a,.tabs a:hover{text-decoration:none} .tabs a:hover{color:var(--text)}
.tabs a.on{color:var(--text);background:color-mix(in srgb,var(--text) 12%,transparent)}
.tag{display:inline-flex;align-items:center;gap:8px;padding:5px 12px;border:1px solid var(--border);
border-radius:999px;font-size:13px;color:var(--muted);text-decoration:none} .tag:hover{color:var(--text)}
.tag::before{content:"";width:7px;height:7px;border-radius:50%;background:var(--muted)}
.tag.live::before{background:var(--ok);box-shadow:0 0 10px var(--ok);animation:blink 2s infinite}
@keyframes blink{50%{opacity:.35}} @media (prefers-reduced-motion:reduce){.tag.live::before{animation:none}}
.statuses{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:16px}
.status{display:flex;align-items:center;gap:12px;padding:16px}
.status .dot{width:12px;height:12px;border-radius:50%;flex:none;background:var(--muted)}
.status.good .dot{background:var(--ok)} .status.bad .dot{background:var(--danger)}
.status.bad{border-color:color-mix(in srgb,var(--danger) 50%,var(--border))}
.events li.status{padding:8px 0;gap:10px;border-width:1px 0 0} .events li.status.bad{border-color:var(--border)}
h2.after{margin-top:28px}
.boxes{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:10px}
.box{position:relative;display:grid;grid-template-columns:auto 1fr;column-gap:8px;align-items:center;padding:10px 12px;
border:1px solid var(--border);border-inline-start:4px solid var(--ok);border-radius:10px;background:var(--surface2);cursor:help}
.box .dot{width:10px;height:10px;border-radius:50%;background:var(--ok)} .box.bad{border-inline-start-color:var(--danger)}
.box.bad .dot{background:var(--danger)} .box.unknown{border-inline-start-color:var(--muted)} .box.unknown .dot{background:var(--muted)}
.box-name{font-weight:600;overflow-wrap:anywhere} .box-note{grid-column:2;font-size:12px;color:var(--muted)}
.box .state{grid-column:2;font-size:12px;font-weight:600} .box.good .state{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
.box.bad .state{color:var(--danger)} .box:hover,.box:focus-visible{border-color:var(--accent);outline:none}
.tip{display:none;position:absolute;z-index:5;inset-inline:0;top:calc(100% - 2px);padding:8px 10px;border-radius:8px;
background:var(--surface);border:1px solid var(--border);box-shadow:var(--shadow);font-size:13px;line-height:1.45;color:var(--text);cursor:auto}
.box:hover .tip,.box:focus .tip{display:block} h3.role{font:500 11px/1.4 ui-monospace,monospace;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);margin:16px 0 8px} h3.role:first-of-type{margin-top:4px}
main.wide{max-width:1280px} .top-head{margin:0 0 12px;align-items:center}
.top-head h1{font:500 12px/1.4 ui-monospace,monospace;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);margin:0}
@media (max-width:1320px){main.wide{margin-inline:16px}}
.hero{display:flex;align-items:center;gap:20px;padding:8px 0 4px;margin-bottom:12px}
.hero .mark{width:52px;height:52px;flex:none} .small-mark{width:18px;height:18px;flex:none}
.hero .mark circle,.small-mark circle{fill:var(--muted)} .hero .mark path,.small-mark path{fill:none;stroke:var(--surface);stroke-width:3;stroke-linecap:round;stroke-linejoin:round}
.hero .mark.good circle,.small-mark.good circle{fill:var(--ok)} .hero .mark.bad circle,.small-mark.bad circle{fill:var(--danger)}
.hero-title{font-size:clamp(34px,5vw,60px);font-weight:300;letter-spacing:-.045em;line-height:1.05}
.hero-text{margin-top:8px;color:var(--muted);font-size:17px;overflow-wrap:anywhere}
.gauges,.tiles,.charts,.pair{display:grid;gap:12px;margin-bottom:16px}
.gauges{grid-template-columns:repeat(3,1fr)} .tiles{grid-template-columns:repeat(4,1fr)} .charts,.pair{grid-template-columns:repeat(2,1fr)}
@media (max-width:900px){.tiles,.charts,.pair{grid-template-columns:1fr 1fr}}
@media (max-width:640px){.gauges,.tiles,.charts,.pair{grid-template-columns:1fr}}
.gauge{text-align:center;--c:var(--ok)} .gauge.warn{--c:var(--warn)} .gauge.bad{--c:var(--danger)} .gauge.unknown{--c:var(--muted)}
.gauge svg{width:170px;max-width:100%} .gauge circle{fill:none;stroke-width:9;stroke-linecap:round}
.gauge .track{stroke:color-mix(in srgb,var(--c) 18%,var(--surface2))} .gauge .fill{stroke:var(--c)}
.gauge text{fill:var(--text);font-size:24px;font-weight:300;letter-spacing:-1px;text-anchor:middle}
.gauge-word{font-weight:600;margin:2px 0} .tile-label{font-size:13px;color:var(--muted);display:flex;align-items:center;gap:8px}
.gauge .tile-label{justify-content:center} .tile-value{font-size:38px;font-weight:300;letter-spacing:-.04em;line-height:1.2;margin:4px 0}
.tile.bad{border-color:color-mix(in srgb,var(--danger) 55%,var(--border))}
.chart{margin:0;padding:16px} .chart figcaption{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap;margin-bottom:8px}
.chart-now{font-size:22px;font-weight:700} .chart svg{width:100%;height:auto;display:block} .chart svg,.gauge svg,.strip svg{direction:ltr}
.chart .grid{stroke:var(--border);stroke-width:1} .chart .axis{fill:var(--muted);font-size:11px;text-anchor:middle}
.chart .axis.end{text-anchor:end;font-variant-numeric:tabular-nums} .chart .area{fill:color-mix(in srgb,var(--accent) 12%,transparent)}
.chart .line{fill:none;stroke:var(--accent);stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.chart .end:not(.axis){fill:var(--accent);stroke:var(--surface);stroke-width:2} .chart .band{fill:transparent}
.chart .band:hover{fill:color-mix(in srgb,var(--accent) 16%,transparent)}
.strip{display:grid;grid-template-columns:150px 1fr 110px;gap:12px;align-items:center;margin:6px 0}
.strip svg{width:100%;height:22px;display:block} .strip rect.good,.key .good{fill:var(--ok);background:var(--ok)}
.strip rect.bad,.key .bad{fill:var(--danger);background:var(--danger)} .strip rect.unknown,.key .unknown{fill:var(--muted);background:var(--muted)}
.strip rect:hover{filter:brightness(1.2)} .strip-name{font-weight:600;font-size:14px}
.day-names{position:relative;height:16px;font-size:11px;color:var(--muted)} .day-names span{position:absolute;padding-left:3px;border-left:1px solid var(--border)}
.pair section.card+section.card{margin-top:0}
@media (max-width:640px){.strip{grid-template-columns:1fr;gap:2px} .days{display:none}}
.legend{display:flex;gap:16px;flex-wrap:wrap;margin-bottom:8px;font-size:13px;color:var(--muted)} .key{display:flex;align-items:center;gap:6px}
.key i{width:12px;height:12px;border-radius:3px;border:1px solid var(--border)}
.bar-row{display:grid;grid-template-columns:150px 1fr 80px;gap:10px;align-items:center;margin:7px 0;font-size:14px}
.bar-name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap} .bar{height:12px;background:var(--surface2);border-radius:4px}
.bar i{display:block;height:12px;background:var(--accent);border-radius:0 4px 4px 0} [dir=rtl] .bar i{border-radius:4px 0 0 4px}
.bar-value{text-align:end;font-variant-numeric:tabular-nums;color:var(--muted)} .card+.gauges,.card+.tiles,.tiles+.card,.pair+.card,.charts+.pair{margin-top:16px}
.status-name{font-weight:700} .status-text{font-size:13px;color:var(--muted)}
.statuses+.card,section.card+section.card{margin-top:16px}
.events{list-style:none;margin:0;padding:0}
.events li{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:10px 0;border-top:1px solid var(--border)}
.events li:first-child{border-top:0}
.code{font-family:ui-monospace,monospace;font-weight:700} .what{flex:1;min-width:200px}
.chan{display:grid;grid-template-columns:180px 1fr auto auto;gap:10px;align-items:center}
.status-pill{display:inline-block;font-size:13px;font-weight:600;padding:4px 12px;border-radius:999px;border:1px solid}
.status-pill.good{color:var(--ok);border-color:color-mix(in srgb,var(--ok) 50%,transparent)}
.status-pill.bad{color:var(--danger);border-color:color-mix(in srgb,var(--danger) 50%,transparent)}
.row{display:flex;gap:10px;flex-wrap:wrap} .row form{margin:0}
fieldset{border:0;padding:0;margin:0;min-width:0} fieldset legend{margin-bottom:6px} .row>div{min-width:160px}
.add .wide{grid-column:span 2}
.stack+.add,.add+.add{margin-top:20px}
@media (max-width:700px){.chan{grid-template-columns:1fr}}
.page-head{display:flex;align-items:flex-start;justify-content:space-between;gap:20px;margin-bottom:20px}
.page-head form{margin:0;flex:none} @media (max-width:640px){.page-head{flex-direction:column}}
.headline{display:flex;align-items:center;gap:14px;margin:0 0 6px;font-size:clamp(26px,3.5vw,38px);
font-weight:300;letter-spacing:-.03em;line-height:1.15;--c:var(--muted)}
.headline::before{content:"";flex:none;align-self:flex-start;margin-top:.4em;width:12px;height:12px;border-radius:50%;background:var(--c);box-shadow:0 0 12px var(--c)}
.headline.good{--c:var(--ok)} .headline.bad{--c:var(--danger)} .headline.run{--c:var(--warn)} .headline.new{--c:var(--sev-medium)}
.page-head .row{flex:none;align-items:center} .page-head .btn-ghost{padding:10px 18px}
.facts{display:grid;grid-template-columns:max-content 1fr;gap:8px 20px;margin:0 0 14px}
.facts dt{color:var(--muted);font-size:13px} .facts dd{margin:0;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.pair>.card{min-width:0}
.split{display:grid;grid-template-columns:minmax(0,2fr) minmax(0,1fr);gap:12px;margin-bottom:16px}
.col{display:grid;gap:12px;align-content:start} .col>section.card+section.card,.split+section.card{margin-top:0}
@media (max-width:1100px){.split{grid-template-columns:1fr}}
.col .add{grid-template-columns:1fr} .col .add .wide{grid-column:auto}
"""

LOGO = """<svg viewBox="0 0 48 48" aria-hidden="true"><path d="M24 3 42 13.5v21L24 45 6 34.5v-21Z"
fill="none" stroke="currentColor" stroke-width="3" style="color:var(--accent)"/><path d="M17 16v16M31 16v16M17 24h14"
stroke="currentColor" stroke-width="3" stroke-linecap="round" style="color:var(--text)"/></svg>"""
