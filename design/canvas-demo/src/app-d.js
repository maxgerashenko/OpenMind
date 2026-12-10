/* OpenMind prototype D "Canvas": node flow Sources -> Signals -> Inputs -> Hypotheses -> Boards. Sample data only. */
const M = window.METHOD;
const VERD={selected:"Selected",validate_first:"Validate first",rejected:"Rejected"}, ICON={selected:"✓",validate_first:"?",rejected:"✕"};
const $=(s,r=document)=>r.querySelector(s);
function h(tag,props={},...kids){const e=document.createElement(tag);for(const [k,v] of Object.entries(props)){if(k==="class")e.className=v;else if(k.startsWith("on"))e.addEventListener(k.slice(2),v);else if(k==="html")e.innerHTML=v;else if(v===true)e.setAttribute(k,"");else if(v!==false&&v!=null)e.setAttribute(k,v);}for(const k of kids.flat(Infinity))if(k!=null&&k!==false)e.append(k.nodeType?k:document.createTextNode(k));return e;}
const SHORT={pain_urgency:"Pain",market_demand:"Demand",willingness_to_pay:"Pay",competition_moat:"Moat",distribution_access:"Reach",build_feasibility:"Build",time_to_revenue:"Speed",retention_potential:"Retain"};
const INPUTS=[
{id:"pain_words",icon:"!",label:"Pain words",desc:"How often people use words like “frustrated”, “manual” or “wasting hours” about the problem.",sample:"7 hits in 3 posts",from:"post title and text"},
{id:"budget_words",icon:"B",label:"Budget words",desc:"Signs that a business already spends on this: “invoice”, “subscription”, “team”, “client”.",sample:"4 hits",from:"post title and text"},
{id:"engagement",icon:"▲",label:"Upvotes",desc:"How many people agreed with the complaint.",sample:"214 points",from:"post score"},
{id:"comments",icon:"“",label:"Comments",desc:"How much discussion the complaint started.",sample:"88 comments",from:"comment count"},
{id:"community",icon:"@",label:"Community",desc:"Whether the people with the problem gather in a place you can reach.",sample:"r/freelance",from:"subreddit or forum"},
{id:"money",icon:"$",label:"$ mentioned",desc:"Dollar amounts people say they pay today or would pay for a fix.",sample:"“$40/mo” today",from:"post text",proposed:true},
{id:"reviews",icon:"★",label:"Reviews",desc:"Ratings and review counts of the tools people use now. Many low ratings mean an opening.",sample:"2.9 stars, 1,240 reviews",from:"marketplace listings",proposed:true},
{id:"capital",icon:"◆",label:"Capital",desc:"Money in the space: funding raised by competitors, and the cost to start.",sample:"2 funded rivals",from:"funding and pricing pages",proposed:true}];
const input=id=>INPUTS.find(x=>x.id===id);
const USES={pain_urgency:["pain_words","engagement","comments"],market_demand:["engagement","comments","reviews"],willingness_to_pay:["budget_words","money"],competition_moat:["pain_words","reviews","capital"],distribution_access:["community"],build_feasibility:["capital"],time_to_revenue:["budget_words","money"],retention_potential:["budget_words"]};
const FORMULA={pain_urgency:"5.0 + 0.5 × pain keywords",market_demand:"5.2 + 0.04 × avg engagement (max +4)",willingness_to_pay:"4.8 + 0.75 × budget keywords (max +4.2)",competition_moat:"5.5 + 1.2 if “legacy” or “overpriced”, else +0.3",distribution_access:"6.0 + 1.5 if from a community",build_feasibility:"7.4 − 0.6 if “enterprise”",time_to_revenue:"6.6 + 0.8 if 2+ budget keywords",retention_potential:"6.2 + 1.2 if “workflow” or “reporting”, else +0.2"};
const CONSTS=[{id:"query",label:"Crawl query",value:"“frustrated with” software small business",note:"Every source is searched for this phrase. Stored in the settings table (crawl_query)."},{id:"pain",label:"Pain keywords",value:M.pain_keywords.length+" words",list:M.pain_keywords,note:"Counted in post titles and bodies. Feed Pain."},{id:"budget",label:"Budget keywords",value:M.budget_keywords.length+" words",list:M.budget_keywords,note:"Signs that someone pays for a fix. Feed Pay and Speed."},{id:"missing",label:"Missing score",value:"counts as 5",note:"A missing criterion score counts as 5 in the weighted score and as 0 for minimum checks."},{id:"mode",label:"Scoring mode",value:"Heuristic",note:"Uses the keyword formulas on each hypothesis. With an LLM configured, the rubric anchors are used instead."},{id:"sched",label:"Schedule",value:"Daily, 6:00 AM",note:"The crawl runs every morning and scores new signals."}];
const state={signed:false,role:"editor",view:"flow",sel:null,sources:structuredClone(SOURCES0),boards:structuredClone(M.presets),board:"balanced_default",pos:{},toast:null,cut:[],inputOff:[],selEdge:null,form:null,adding:false,confirmRm:null,q:""};
const crit=id=>M.criteria.find(c=>c.id===id), board=id=>state.boards.find(b=>b.id===(id||state.board));
function evaluate(scores,p){const tot=Object.values(p.weights).reduce((a,b)=>a+b,0)||1;let s=0;for(const [k,w] of Object.entries(p.weights))s+=(scores[k]??5)*w/tot;const score=Math.round(Math.min(100,s*10)*10)/10;const failed=Object.entries(p.min_criterion_scores).filter(([k,m])=>(scores[k]??0)<m).map(([k,m])=>({id:k,actual:scores[k]??0,min:m}));let verdict="rejected";if(score>=p.min_selected_score&&!failed.length)verdict="selected";else if(score>=p.min_validate_score&&failed.length<=1)verdict="validate_first";return{score,verdict,failed};}
const rowsFor=b=>IDEAS.map(i=>({...i,...evaluate(i.scores,b)})).sort((a,b)=>b.score-a.score);
const pct=(b,k)=>{const t=Object.values(b.weights).reduce((a,c)=>a+c,0)||1;return Math.round((b.weights[k]||0)/t*100);};
const counts=b=>{const r=rowsFor(b);return{selected:r.filter(x=>x.verdict==="selected").length,validate_first:r.filter(x=>x.verdict==="validate_first").length,rejected:r.filter(x=>x.verdict==="rejected").length,top:r[0]};};
const avg=k=>IDEAS.reduce((a,i)=>a+i.scores[k],0)/IDEAS.length;
const fmtDate=s=>s?new Date(s).toLocaleDateString("en",{month:"short",day:"numeric"}):"never";
const Verdict=v=>h("span",{class:"pill "+v},h("i",{"aria-hidden":"true"},ICON[v])," ",VERD[v]);
function toast(msg){state.toast=msg;render();clearTimeout(toast.t);toast.t=setTimeout(()=>{state.toast=null;render();},2600);}
const select=(type,id)=>{state.selEdge=null;state.scrollSel=true;state.sel={type,id};state.confirmRm=null;render();};

/* ---------- node layout ---------- */
const COLS={source:{x:20,w:180,step:92,label:"Sources"},data:{x:228,w:140,label:"Dataset"},input:{x:396,w:190,step:96,label:"Inputs"},hyp:{x:622,w:236,step:122,label:"Hypotheses"},board:{x:898,w:244,step:168,label:"Boards"}};
const TOP=46, PORT=21;
function nodes(){const n=[];state.sources.forEach((s,i)=>n.push({key:"source:"+s.id,type:"source",id:s.id,x:COLS.source.x,y:TOP+i*COLS.source.step}));
 n.push({key:"data:signals",type:"data",id:"signals",x:COLS.data.x,y:TOP+300});
 INPUTS.forEach(({id:f},i)=>n.push({key:"input:"+f,type:"input",id:f,x:COLS.input.x,y:TOP+i*COLS.input.step}));
 M.criteria.forEach((c,i)=>n.push({key:"hyp:"+c.id,type:"hyp",id:c.id,x:COLS.hyp.x,y:TOP+i*COLS.hyp.step}));
 state.boards.forEach((b,i)=>n.push({key:"board:"+b.id,type:"board",id:b.id,x:COLS.board.x,y:TOP+i*COLS.board.step}));
 n.forEach(o=>{const p=state.pos[o.key];if(p){o.x=p.x;o.y=p.y;}});return n;}
const PROVIDES={hn:["pain_words","budget_words","engagement","comments"],reddit_saas:["pain_words","budget_words","engagement","comments","community"],reddit_freelance:["pain_words","budget_words","engagement","comments","community","money"],indiehackers:["pain_words","community","money","capital"],producthunt:["engagement","comments","reviews"]};
const provides=(sid,f)=>(PROVIDES[sid]||["pain_words","budget_words"]).includes(f);
const inputOff=f=>input(f).proposed||state.inputOff.includes(f);
function edges(N){const by=Object.fromEntries(N.map(n=>[n.key,n]));const E=[];
 state.sources.forEach(s=>{if(!state.cut.includes(s.id))E.push({a:"source:"+s.id,b:"data:signals",off:!s.enabled});});
 INPUTS.forEach(({id:f})=>{if(!state.inputOff.includes(f))E.push({a:"data:signals",b:"input:"+f,off:input(f).proposed});});
 for(const [c,fs] of Object.entries(USES))fs.forEach(f=>E.push({a:"input:"+f,b:"hyp:"+c,off:inputOff(f)}));
 const b=board();M.criteria.forEach(c=>{if(pct(b,c.id)>0)E.push({a:"hyp:"+c.id,b:"board:"+b.id,w:pct(b,c.id)});});
 return E.map(e=>({...e,key:e.a+">"+e.b,A:by[e.a],B:by[e.b]})).filter(e=>e.A&&e.B);}
function removeEdge(key){const [a,b]=key.split(">"),[at,aid]=a.split(":"),[bt,bid]=b.split(":");state.selEdge=null;
 if(at==="source"){const x=state.sources.find(o=>o.id===aid);x.enabled=false;state.cut.push(aid);return toast(x.name+" disconnected. It is not active now.");}
 if(at==="data"){state.inputOff.push(bid);return toast(input(bid).label+" disconnected. Hypotheses stop using it.");}
 if(at==="input"){USES[bid]=USES[bid].filter(y=>y!==aid);return toast(input(aid).label+" disconnected from "+SHORT[bid]);}
 if(at==="hyp"){const bd=board(bid);bd.weights[aid]=0;return toast(SHORT[aid]+" removed from "+bd.name+". Other weights rebalanced.");}}
function nodeBody(n){
 if(n.type==="source"){const s=state.sources.find(x=>x.id===n.id);return[h("div",{class:"nt"},s.name),h("div",{class:"nm"},h("label",{class:"sw mini-sw",title:s.enabled?"Active":"Not active"},h("input",{type:"checkbox",checked:s.enabled,disabled:state.role!=="editor","aria-label":s.name+" active",onchange:()=>{s.enabled=!s.enabled;if(s.enabled)state.cut=state.cut.filter(x=>x!==s.id);toast(s.name+(s.enabled?" is active":" is not active"));}}),h("span",{class:"tr"})),s.enabled?"Active":"Not active",s.note?" · blocked":"",h("span",{class:"grow"}),h("b",{},s.signals))];}
 if(n.type==="data"){const tot=state.sources.filter(s=>s.enabled).reduce((a,s)=>a+s.signals,0);return[h("div",{class:"nt"},"Raw signals"),h("div",{class:"bign"},tot.toLocaleString()),h("div",{class:"nm"},"posts from "+state.sources.filter(s=>s.enabled).length+" active sources")];}
 if(n.type==="input"){const x=input(n.id);return[h("div",{class:"nt"},h("span",{class:"iic"},x.icon),x.label,x.proposed?h("em",{class:"prop"},"proposed"):null),h("div",{class:"nm"},x.sample)];}
 if(n.type==="hyp"){const c=crit(n.id);return[h("div",{class:"nt"},c.name,c.is_killer_risk?h("em",{class:"risk"},"risk"):null),h("div",{class:"nm fx"},FORMULA[n.id]),h("div",{class:"nm"},h("span",{class:"mini"},h("i",{style:`width:${avg(n.id)*10}%`})),h("b",{},"avg "+avg(n.id).toFixed(1)))];}
 const b=board(n.id),c=counts(b);return[h("div",{class:"nt"},b.name),h("div",{class:"stack",title:"Weights"},M.criteria.map((k,i)=>h("i",{style:`width:${pct(b,k.id)}%;opacity:${1-i*.09}`,title:SHORT[k.id]+" "+pct(b,k.id)+"%"}))),h("div",{class:"nm vc"},h("span",{class:"pill selected"},"✓ "+c.selected),h("span",{class:"pill validate_first"},"? "+c.validate_first),h("span",{class:"pill rejected"},"✕ "+c.rejected)),h("div",{class:"nm"},"Top: "+c.top.title+" ",h("b",{},c.top.score.toFixed(1)))];}
const TYPE_LABEL={source:"Source",data:"Dataset",input:"Input",hyp:"Hypothesis",board:"Board"};
function related(N,E){if(!state.sel)return null;const k=state.sel.type+":"+state.sel.id;if(!N.some(n=>n.key===k))return null;
 const fwd=new Set([k]),back=new Set([k]);let grew=true;
 while(grew){grew=false;for(const e of E){
  if(fwd.has(e.a)&&!fwd.has(e.b)){if(state.sel.type==="source"&&e.a==="data:signals"&&!provides(state.sel.id,e.b.split(":")[1]))continue;fwd.add(e.b);grew=true;}
  if(back.has(e.b)&&!back.has(e.a)&&!e.a.startsWith("source:")){back.add(e.a);grew=true;}}}
 if(back.has("data:signals")){const ins=state.sel.type==="data"?INPUTS.map(x=>x.id):[...back].filter(x=>x.startsWith("input:")).map(x=>x.split(":")[1]);for(const e of E)if(e.a.startsWith("source:")&&ins.some(f=>provides(e.a.split(":")[1],f)))back.add(e.a);}
 return new Set([...fwd,...back]);}
function ends(e){return{x1:e.A.x+COLS[e.A.type].w,y1:e.A.y+PORT,x2:e.B.x,y2:e.B.y+PORT};}
function path(e){const {x1,y1,x2,y2}=ends(e),dx=Math.max(40,(x2-x1)/2);return`M${x1},${y1} C${x1+dx},${y1} ${x2-dx},${y2} ${x2},${y2}`;}
function drawEdges(svg,N){const E=edges(N),rel=related(N,E),ed=state.role==="editor";svg.innerHTML=E.map(e=>{const on=rel&&rel.has(e.a)&&rel.has(e.b),pick=state.selEdge===e.key;return`<path d="${path(e)}" class="e t-${e.A.type}${e.off?" off":""}${pick?" pick":rel?(on?" hi":" dim"):""}" style="stroke-width:${e.w!=null?Math.max(1,e.w/5):1.5}"/>`+(ed?`<path d="${path(e)}" class="hit" data-key="${e.key}"><title>Click to select this connection</title></path>`:"");}).join("")+`<path id="temp" class="e temp" d=""/>`;
 svg.querySelectorAll(".hit").forEach(x=>x.addEventListener("click",()=>{state.selEdge=state.selEdge===x.dataset.key?null:x.dataset.key;state.sel=null;render();}));
 const old=svg.parentNode?.querySelector(".edel");if(old)old.remove();const se=E.find(e=>e.key===state.selEdge);
 if(se&&svg.parentNode){const {x1,y1,x2,y2}=ends(se);svg.parentNode.append(h("button",{class:"edel",style:`left:${(x1+x2)/2}px;top:${(y1+y2)/2}px`,onclick:()=>removeEdge(se.key)},"✕ Delete connection"));}}
function Canvas(){const N=nodes(),E=edges(N),rel=related(N,E);
 const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");svg.setAttribute("class","edges");
 const wrap=h("div",{class:"canvas",onclick:e=>{if(e.target===wrap||e.target===svg){state.sel=null;state.selEdge=null;render();}}});wrap.append(svg);
 for(const [t,c] of Object.entries(COLS))wrap.append(h("div",{class:"collabel t-"+t,style:`left:${c.x}px`},c.label,t==="source"&&state.role==="editor"?h("button",{class:"plus",title:"Add source",onclick:()=>{state.sel={type:"sources"};state.adding=true;render();}},"+"):null));
 N.forEach(n=>{const k=n.key,isSel=state.sel&&state.sel.type+":"+state.sel.id===k;
  const el=h("div",{"data-key":k,class:`node t-${n.type}${isSel?" sel":""}${rel&&!rel.has(k)?" dim":""}${n.type==="board"&&n.id===state.board?" active":""}${n.type==="source"&&!state.sources.find(s=>s.id===n.id).enabled?" paused":""}`,style:`left:${n.x}px;top:${n.y}px;width:${COLS[n.type].w}px`,tabindex:0,role:"button","aria-label":TYPE_LABEL[n.type]+" "+n.id,onkeydown:e=>{if(e.key==="Enter"){if(n.type==="board")state.board=n.id;select(n.type,n.id);}}},
   h("span",{class:"port in"}),h("span",{class:"port out",title:"Drag to connect"}),h("div",{class:"nh"},h("span",{class:"nk"},TYPE_LABEL[n.type])),nodeBody(n));
  let start=null,moved=false;
  const out=el.querySelector(".port.out");let link=null;
  out.addEventListener("pointerdown",e=>{if(state.role!=="editor")return;e.stopPropagation();e.preventDefault();link=true;out.setPointerCapture(e.pointerId);wrap.classList.add("linking");});
  out.addEventListener("pointermove",e=>{if(!link)return;const r=wrap.getBoundingClientRect(),x1=n.x+COLS[n.type].w,y1=n.y+PORT,x2=e.clientX-r.left,y2=e.clientY-r.top,dx=Math.max(30,Math.abs(x2-x1)/2);svg.querySelector("#temp").setAttribute("d",`M${x1},${y1} C${x1+dx},${y1} ${x2-dx},${y2} ${x2},${y2}`);});
  out.addEventListener("pointerup",e=>{if(!link)return;link=null;wrap.classList.remove("linking");out.releasePointerCapture(e.pointerId);const t=document.elementFromPoint(e.clientX,e.clientY)?.closest(".node");connect(n,t?.dataset.key);});
  el.addEventListener("pointerdown",e=>{if(e.target.closest("button,label,.port"))return;start={px:e.clientX,py:e.clientY,x:n.x,y:n.y};moved=false;el.setPointerCapture(e.pointerId);});
  el.addEventListener("pointermove",e=>{if(!start)return;const dx=e.clientX-start.px,dy=e.clientY-start.py;if(!moved&&Math.abs(dx)+Math.abs(dy)<5)return;moved=true;n.x=Math.max(0,start.x+dx);n.y=Math.max(30,start.y+dy);state.pos[k]={x:n.x,y:n.y};el.style.left=n.x+"px";el.style.top=n.y+"px";drawEdges(svg,N);});
  el.addEventListener("pointerup",()=>{if(start&&!moved){if(n.type==="board")state.board=n.id;select(n.type,n.id);}start=null;});
  wrap.append(el);});
 wrap.append(h("p",{class:"hint"},state.role==="editor"?"Drag from the dot on a node’s right edge to connect. Click any line, then Delete connection (or press Delete). Dashed means not active.":"View only. Dashed means not active."));drawEdges(svg,N);return wrap;}
function connect(a,key){if(!key){render();return;}const [tt,tid]=key.split(":");
 if(a.type==="input"&&tt==="hyp"){if(USES[tid].includes(a.id))return toast("Already connected");USES[tid].push(a.id);return toast(input(a.id).label+" now feeds "+SHORT[tid]);}
 if(a.type==="source"&&tt==="data"){const s=state.sources.find(x=>x.id===a.id);s.enabled=true;state.cut=state.cut.filter(x=>x!==a.id);return toast(s.name+" is active");}
 if(a.type==="hyp"&&tt==="board"){const b=board(tid);state.board=tid;if(!b.weights[a.id])b.weights[a.id]=.1;state.sel={type:"board",id:tid};return toast(SHORT[a.id]+" counts in "+b.name);}
 if(a.type==="data"&&tt==="input"){state.inputOff=state.inputOff.filter(x=>x!==tid);return toast(input(tid).label+" reconnected");}
 toast("Connect a source to the dataset, an input to a hypothesis, or a hypothesis to a board");}
function Consts(){return h("div",{class:"consts","aria-label":"Constants"},h("span",{class:"cl"},"Constants"),CONSTS.map(c=>h("button",{class:"const"+(state.sel?.type==="const"&&state.sel.id===c.id?" on":""),onclick:()=>select("const",c.id)},h("span",{},c.label),h("b",{},c.value))),h("span",{class:"grow"}),h("button",{class:"btn ghost sm",onclick:()=>{state.pos={};render();}},"Tidy layout"));}

/* ---------- right pane ---------- */
function Pane(){const s=state.sel;if(!s)return null;const close=h("button",{class:"x","aria-label":"Close details",onclick:()=>{state.sel=null;render();}},"×");
 const head=(kind,title,extra)=>h("header",{class:"ph2"},h("div",{},h("span",{class:"nk t-"+(s.type==="sources"?"source":s.type)},kind),h("h2",{},title)),extra,close);
 const kv=(k,v)=>h("div",{class:"kv"},h("span",{},k),h("b",{},v));
 if(s.type==="source"){const x=state.sources.find(o=>o.id===s.id);if(!x)return null;const edit=state.role==="editor";return h("aside",{class:"pane"},head("Source",x.name),
  h("p",{class:"sub"},x.description),h("div",{class:"kvs"},kv("Status",x.enabled?"Active":"Paused"),kv("Signals",x.signals.toLocaleString()),kv("Last crawl",fmtDate(x.last_crawled_at)),kv("Id",x.id)),
  x.note?h("div",{class:"warn"},x.note+". The last crawl got no posts from this site."):null,
  h("a",{class:"sub",href:x.url,onclick:e=>e.preventDefault()},x.url),h("h3",{},"Provides"),h("div",{},INPUTS.filter(i=>provides(x.id,i.id)).map(i=>h("button",{class:"chipb",onclick:()=>select("input",i.id)},i.icon+" "+i.label))),
  edit?h("div",{class:"pact"},h("label",{class:"sw"},h("input",{type:"checkbox",checked:x.enabled,onchange:()=>{x.enabled=!x.enabled;toast(x.name+(x.enabled?" resumed":" paused"));}}),h("span",{class:"tr"}),h("span",{class:"swl"},x.enabled?"Crawling":"Paused")),
   state.confirmRm===x.id?h("div",{class:"confirm"},h("p",{},"Remove "+x.name+"? Its "+x.signals+" saved signals stay in the database."),h("button",{class:"btn ghost",onclick:()=>{state.confirmRm=null;render();}},"Keep source"),h("button",{class:"btn danger solid",onclick:()=>{state.sources=state.sources.filter(o=>o!==x);state.sel={type:"sources"};toast(x.name+" removed");}},"Remove source")):h("button",{class:"btn ghost danger",onclick:()=>{state.confirmRm=x.id;render();}},"Remove")):h("p",{class:"note"},"View-only account. Ask an owner to change sources."),
  h("button",{class:"linkb",onclick:()=>{state.sel={type:"sources"};render();}},"See all sources"));}
 if(s.type==="sources"){const edit=state.role==="editor";return h("aside",{class:"pane"},head("Sources","All sources",edit?h("button",{class:"btn sm",onclick:()=>{state.adding=!state.adding;render();}},state.adding?"Cancel":"Add source"):null),
  state.adding&&edit?AddForm():null,
  h("ul",{class:"plist"},state.sources.map(x=>h("li",{},h("button",{class:"prow",onclick:()=>select("source",x.id)},h("span",{class:"dot"+(x.enabled?" on":"")}),h("span",{class:"grow"},h("b",{},x.name),h("small",{},(x.enabled?"Active":"Paused")+(x.note?" · "+x.note:"")+" · last crawl "+fmtDate(x.last_crawled_at))),h("b",{},x.signals))))),
  h("p",{class:"sub"},"Crawl status: last run Dec 10, 6:02 AM. "+state.sources.filter(x=>x.enabled).length+" sources read, 1 blocked."));}
 if(s.type==="data")return h("aside",{class:"pane"},head("Dataset","Raw signals"),h("p",{class:"sub"},"Every crawled post is saved here before anything is scored. Hypotheses only read these fields."),
  h("h3",{},"Posts by source"),HBars(state.sources.map(x=>[x.name,x.enabled?x.signals:0])),h("h3",{},"Information points taken from each post"),h("ul",{class:"plist"},INPUTS.map(x=>h("li",{},h("button",{class:"prow",onclick:()=>select("input",x.id)},h("span",{class:"iic"},x.icon),h("span",{class:"grow"},h("b",{},x.label,x.proposed?" (proposed)":""),h("small",{},x.desc)))))));
 if(s.type==="input"){const x=input(s.id);const used=Object.keys(USES).filter(c=>USES[c].includes(s.id));return h("aside",{class:"pane"},head("Input",[h("span",{class:"iic"},x.icon)," ",x.label]),h("p",{},x.desc),x.proposed?h("div",{class:"warn"},"Proposed. The crawler does not collect this yet, so it does not change scores today."):null,h("div",{class:"kvs"},kv("Example",x.sample),kv("Read from",x.from)),h("h3",{},"Provided by"),h("ul",{class:"plist"},state.sources.filter(o=>provides(o.id,x.id)).map(o=>h("li",{},h("button",{class:"prow",onclick:()=>select("source",o.id)},h("span",{class:"dot"+(o.enabled?" on":"")}),h("span",{class:"grow"},h("b",{},o.name),h("small",{},o.enabled?"Active":"Not active")))))),h("h3",{},used.length?"Feeds "+used.length+" hypotheses":"Not connected to a hypothesis"),h("ul",{class:"plist"},used.map(c=>h("li",{},h("button",{class:"prow",onclick:()=>select("hyp",c)},h("span",{class:"grow"},h("b",{},crit(c).name),h("small",{},FORMULA[c])))))),h("p",{class:"sub"},"To connect it to another hypothesis, drag from this node’s right dot onto the hypothesis."));}
 if(s.type==="hyp"){const c=crit(s.id);return h("aside",{class:"pane"},head("Hypothesis",c.name),h("p",{},c.description),
  h("h3",{},"Formula"),h("div",{class:"formula"},h("b",{},"score = "),FORMULA[s.id]),h("p",{class:"sub"},c.heuristic_input),
  h("h3",{},"Inputs"),h("div",{},USES[s.id].map(f=>h("button",{class:"chipb",onclick:()=>select("input",f)},input(f).icon+" "+input(f).label))),
  h("h3",{},"Score per idea"),HBars(IDEAS.map(i=>[i.title,i.scores[s.id]]).sort((a,b)=>b[1]-a[1]),10,1),
  h("h3",{},"Weight in each board"),HBars(state.boards.map(b=>[b.name,pct(b,s.id)]),40,0,"%"),
  h("details",{},h("summary",{},"Scoring guide (1-10)"),h("ul",{},Object.entries(c.scoring_anchors).map(([k,v])=>h("li",{},h("b",{},k+": "),v)))));}
 if(s.type==="board"){const b=board(s.id);return h("aside",{class:"pane"},head("Board",b.name),h("p",{class:"sub"},b.description),
  h("div",{class:"pact"},h("button",{class:"btn",onclick:()=>{state.board=b.id;state.view="results";state.sel=null;render();}},"Open results"),h("button",{class:"btn ghost",onclick:()=>{Object.assign(b,structuredClone(M.presets.find(p=>p.id===b.id)));toast(b.name+" reset");}},"Reset weights")),
  h("h3",{},"Hypothesis weights"),h("p",{class:"sub"},"Drag to rebalance. Weights always add up to 100%."),
  M.criteria.map(c=>h("label",{class:"wrow"},h("span",{},SHORT[c.id]),h("input",{type:"range",min:0,max:40,value:pct(b,c.id),disabled:state.role!=="editor","aria-label":c.name+" weight",oninput:e=>{b.weights[c.id]=+e.target.value/100;live(b);}}),h("b",{"data-w":c.id},pct(b,c.id)+"%"))),
  h("h3",{},"Bars to clear"),h("div",{class:"thr2"},h("label",{class:"fld"},h("span",{},"Selected at"),h("input",{type:"number",min:0,max:100,value:b.min_selected_score,disabled:state.role!=="editor",oninput:e=>{b.min_selected_score=+e.target.value;live(b);}})),h("label",{class:"fld"},h("span",{},"Validate first at"),h("input",{type:"number",min:0,max:100,value:b.min_validate_score,disabled:state.role!=="editor",oninput:e=>{b.min_validate_score=+e.target.value;live(b);}}))),
  h("p",{class:"sub"},"Minimums: "+(Object.entries(b.min_criterion_scores).map(([k,v])=>SHORT[k]+" "+v).join(", ")||"none")),
  h("h3",{},"Result"),h("div",{id:"live"},LiveList(b)),
  state.role==="editor"?h("button",{class:"btn ghost",onclick:()=>toast("Saved as a custom copy (prototype)")},"Save as custom copy"):null);}
 if(s.type==="const"){const c=CONSTS.find(x=>x.id===s.id);return h("aside",{class:"pane"},head("Constant",c.label),h("div",{class:"formula"},c.value),h("p",{},c.note),c.list?h("div",{},c.list.map(w=>h("span",{class:"tag"},w))):null);}
 if(s.type==="idea"){const b=board(),r=rowsFor(b).find(x=>x.idea_id===s.id);const tot=Object.values(b.weights).reduce((a,c)=>a+c,0)||1;const sec=(t,x)=>h("div",{class:"dsec"},h("h3",{},t),h("p",{},x));
  return h("aside",{class:"pane wide"},head("Idea",r.title),h("p",{class:"sub"},r.one_liner),h("div",{class:"scoreline"},h("b",{class:"bigscore"},r.score.toFixed(1)),h("span",{class:"sub"},"of 100 on "+b.name),Verdict(r.verdict)),
   r.failed.length?h("div",{class:"warn"},"Below the minimum: "+r.failed.map(f=>`${SHORT[f.id]} ${f.actual.toFixed(1)} (needs ${f.min})`).join(", ")+"."):null,
   h("h3",{},"Where the score comes from"),h("p",{class:"sub"},"Hypothesis score × weight = points."),h("div",{class:"contrib"},M.criteria.map(c=>{const w=(b.weights[c.id]||0)/tot,pts=r.scores[c.id]*w*10,bad=r.failed.some(f=>f.id===c.id);return h("button",{class:"crow"+(bad?" fail":""),onclick:()=>{state.view="flow";select("hyp",c.id);}},h("span",{},SHORT[c.id]),h("span",{class:"cx"},r.scores[c.id].toFixed(1)+" × "+Math.round(w*100)+"%"),h("span",{class:"bt"},h("span",{class:"bf",style:`width:${pts/20*100}%`})),h("b",{},pts.toFixed(1)));})),
   sec("Who it is for",r.target_icp),sec("Problem",r.problem),sec("Solution",r.solution),sec("Money",r.monetization),sec("First customers",r.distribution_wedge),sec("MVP scope",r.mvp_scope),
   h("h3",{},"Evidence"),h("ul",{class:"ev"},r.source_urls.map(u=>h("li",{},h("a",{href:u,onclick:e=>e.preventDefault()},u)))));}
 return null;}
function LiveList(b){const c=counts(b);return[h("div",{class:"vc"},h("span",{class:"pill selected"},"✓ "+c.selected+" selected"),h("span",{class:"pill validate_first"},"? "+c.validate_first+" validate"),h("span",{class:"pill rejected"},"✕ "+c.rejected+" rejected")),h("ol",{class:"livel"},rowsFor(b).map(r=>h("li",{},h("span",{},r.title),h("span",{class:"vi "+r.verdict,title:VERD[r.verdict]},ICON[r.verdict]),h("b",{},r.score.toFixed(1)))))];}
function live(b){document.querySelectorAll("[data-w]").forEach(e=>e.textContent=pct(b,e.dataset.w)+"%");const l=$("#live");if(l)l.replaceChildren(...LiveList(b).flat());const c=$(".canvas");if(c)c.replaceWith(Canvas());}
function HBars(items,max,dec=0,suf=""){const m=max||Math.max(1,...items.map(i=>i[1]));return h("div",{class:"hbars"},items.map(([l,v])=>h("div",{class:"hb"},h("span",{title:l},l),h("span",{class:"bt"},h("span",{class:"bf",style:`width:${v/m*100}%`})),h("b",{},v.toFixed(dec)+suf))));}
function AddForm(){const f=state.form||(state.form={id:"",name:"",description:"",url:""});const err={};
 if(f.id&&!/^[a-z0-9][a-z0-9_-]{1,39}$/.test(f.id))err.id="Use 2-40 characters: a-z, 0-9, _ or -.";if(f.id&&state.sources.some(s=>s.id===f.id))err.id="A source with this id already exists.";if(f.url&&!/^https?:\/\/\S+$/i.test(f.url))err.url="Start with http:// or https://.";
 const ok=f.id&&f.name&&!err.id&&!err.url;const fld=(k,label,ph,hint)=>h("label",{class:"fld"+(err[k]?" bad":"")},h("span",{},label),h("input",{value:f[k],placeholder:ph,id:"f_"+k,oninput:e=>{f[k]=e.target.value;state.focus="f_"+k;render();}}),h("small",{},err[k]||hint||""));
 return h("form",{class:"addform",onsubmit:e=>{e.preventDefault();if(!ok)return;state.sources.push({...f,enabled:true,signals:0,last_crawled_at:null});state.form=null;state.adding=false;toast(f.name+" added. First crawl tomorrow morning.");}},fld("name","Name","Indie Hackers"),fld("id","Id","indie_hackers","Short and permanent."),fld("url","Address","https://…","Optional"),fld("description","What it covers","Founder posts and complaints"),h("button",{class:"btn",disabled:!ok},"Add source"));}

/* ---------- pages ---------- */
function Chart(){const W=640,H=130,p=28;const x=i=>p+i*(W-2*p)/(RUNS.length-1),y=v=>H-p-(v-40)*(H-2*p)/40;const line=k=>RUNS.map((r,i)=>(i?"L":"M")+x(i)+","+y(r[k])).join(" ");
 const svg=`<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Best and average score per run">${[40,60,80].map(v=>`<line x1="${p}" x2="${W-p}" y1="${y(v)}" y2="${y(v)}" class="grid"/><text x="2" y="${y(v)+4}" class="ax">${v}</text>`).join("")}<path d="${line("best")}" class="l1" fill="none"/><path d="${line("avg")}" class="l2" fill="none"/>${RUNS.map((r,i)=>`<circle cx="${x(i)}" cy="${y(r.best)}" r="3.5" class="d1"/><circle cx="${x(i)}" cy="${y(r.avg)}" r="3" class="d2"/><text x="${x(i)}" y="${H-6}" text-anchor="middle" class="ax">${r.date.slice(5)}</text>`).join("")}</svg>`;
 return h("figure",{class:"chart"},h("figcaption",{},h("b",{},"Score by crawl run"),h("span",{class:"key"},h("i",{class:"k1"}),"Best",h("i",{class:"k2"}),"Average")),h("div",{html:svg}));}
function BoardTabs(){return h("div",{class:"btabs",role:"tablist"},state.boards.map(b=>h("button",{role:"tab","aria-selected":b.id===state.board,class:b.id===state.board?"on":"",onclick:()=>{state.board=b.id;if(state.sel?.type!=="idea")state.sel=null;render();}},b.name)));}
function Results(){const b=board(),R=rowsFor(b).filter(r=>!state.q||(r.title+r.target_icp+r.tags.join(" ")).toLowerCase().includes(state.q.toLowerCase())),c=counts(b);
 return h("div",{class:"page"},h("div",{class:"phrow"},h("div",{},h("h1",{},"Board results"),h("p",{class:"sub"},"Ideas ranked by the board you pick. Click an idea to see where its score comes from.")),h("button",{class:"btn ghost",onclick:()=>{state.view="flow";select("board",b.id);}},"Rebalance this board")),
  h("div",{class:"tile wide solo"},Chart()),
  BoardTabs(),
  h("div",{class:"tiles"},h("div",{class:"tile"},h("small",{},"Top score"),h("b",{},c.top.score.toFixed(1)),h("span",{class:"sub"},c.top.title)),h("div",{class:"tile"},h("small",{},"Verdicts"),h("div",{class:"dist"},["selected","validate_first","rejected"].map(v=>c[v]?h("i",{class:v,style:`flex:${c[v]}`},c[v]):null)),h("span",{class:"sub"},c.selected+" selected · "+c.validate_first+" validate first · "+c.rejected+" rejected"))),
  h("label",{class:"fld search"},h("span",{},"Search"),h("input",{type:"search",placeholder:"Title, customer or tag",value:state.q,oninput:e=>{state.q=e.target.value;state.focusQ=true;render();}})),
  R.length?h("table",{class:"rank"},h("thead",{},h("tr",{},h("th",{},"#"),h("th",{},"Idea"),M.criteria.map(k=>h("th",{class:"num hide-md",title:k.name},SHORT[k.id])),h("th",{},"Verdict"),h("th",{class:"num"},"Score"))),h("tbody",{},R.map((r,i)=>h("tr",{tabindex:0,class:state.sel?.type==="idea"&&state.sel.id===r.idea_id?"on":"",onclick:()=>select("idea",r.idea_id),onkeydown:e=>{if(e.key==="Enter")select("idea",r.idea_id);}},h("td",{class:"rk"},i+1),h("td",{},h("b",{},r.title),h("div",{class:"sub"},r.target_icp)),M.criteria.map(k=>h("td",{class:"num hide-md heat"+(r.failed.some(f=>f.id===k.id)?" fail":""),style:`--v:${(r.scores[k.id]-3)/7}`},r.scores[k.id].toFixed(1))),h("td",{},Verdict(r.verdict)),h("td",{class:"num"},h("b",{class:"score"},r.score.toFixed(1))))))):h("div",{class:"empty"},h("b",{},"No ideas match"),h("p",{},"Clear the search to see all ideas."),h("button",{class:"btn",onclick:()=>{state.q="";render();}},"Clear search")));}
function Stats(){return h("div",{class:"page"},h("h1",{},"Statistics"),h("p",{class:"sub"},"How the crawl and the scoring are doing across runs, sources and boards."),
 h("div",{class:"sgrid"},h("div",{class:"tile wide"},Chart()),
  h("div",{class:"tile"},h("h3",{},"Signals by source"),HBars(state.sources.map(s=>[s.name,s.signals]))),
  h("div",{class:"tile"},h("h3",{},"Average score by hypothesis"),HBars(M.criteria.map(c=>[SHORT[c.id],avg(c.id)]),10,1)),
  h("div",{class:"tile wide"},h("h3",{},"Same ideas, different boards"),h("table",{class:"rank cmp"},h("thead",{},h("tr",{},h("th",{},"Idea"),state.boards.map(b=>h("th",{class:"num"},b.name.split(/ \/ | /).slice(0,2).join(" "))))),h("tbody",{},IDEAS.map(i=>h("tr",{},h("td",{},i.title),state.boards.map(b=>{const e=evaluate(i.scores,b);return h("td",{class:"num"},h("span",{class:"vi "+e.verdict,title:VERD[e.verdict]},ICON[e.verdict])," ",e.score.toFixed(1));}))))))));}

/* ---------- shell ---------- */
const IC={flow:'<circle cx="5" cy="6" r="2.5"/><circle cx="5" cy="18" r="2.5"/><circle cx="19" cy="12" r="2.5"/><path d="M7.5 6C13 6 11 12 16.5 12M7.5 18C13 18 11 12 16.5 12"/>',sources:'<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/>',data:'<path d="M8 6h12M8 12h12M8 18h12"/><circle cx="4" cy="6" r="1"/><circle cx="4" cy="12" r="1"/><circle cx="4" cy="18" r="1"/>',results:'<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M9 10v10"/>',stats:'<path d="M4 20V10M10 20V4M16 20v-7M21 20H3"/>'};
const MENU=[["flow","Flow",null],["sources","Sources","sources"],["data","Inputs","data"],["results","Results",null],["stats","Stats",null]];
function Menu(){return h("nav",{class:"menu","aria-label":"Main"},h("div",{class:"brand",title:"OpenMind"},h("span",{class:"mark"},"◐")),
 MENU.map(([k,l,pane])=>{const on=pane?state.view==="flow"&&state.sel?.type===pane:state.view===k&&!(k==="flow"&&["sources","data"].includes(state.sel?.type));return h("button",{class:"mb"+(on?" on":""),"aria-current":on?"page":null,onclick:()=>{if(pane){state.view="flow";state.sel={type:pane,id:"signals"};}else{state.view=k;state.sel=null;}render();}},h("span",{class:"mi",html:`<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${IC[k]}</svg>`}),h("span",{class:"ml"},l));}),
 h("div",{class:"grow"}),h("span",{class:"av",title:state.role==="editor"?"you@example.com · Can edit":"viewer@example.com · View only"},"M"),h("button",{class:"mb",onclick:()=>{state.signed=false;render();}},h("span",{class:"ml"},"Sign out")));}
function SignIn(){return h("main",{class:"signin"},h("div",{class:"signin-card"},h("div",{class:"mark"},"◐"),h("h1",{},"OpenMind"),h("p",{class:"lede"},"Turn what people complain about online into ranked business ideas."),h("button",{class:"gbtn",onclick:()=>{state.signed=true;render();}},h("span",{class:"g"},"G"),"Continue with Google"),h("p",{class:"fine"},"Private workspace. Only approved Google accounts can open it.")));}
function Demo(){return h("div",{class:"demo"},h("span",{},"Prototype · sample data · D · Canvas"),h("span",{class:"grow"}),h("label",{},"Account",h("select",{onchange:e=>{state.role=e.target.value;render();}},h("option",{value:"editor",selected:state.role==="editor"},"Allowed editor"),h("option",{value:"viewer",selected:state.role==="viewer"},"View only"))),h("button",{onclick:()=>{state.signed=!state.signed;render();}},state.signed?"Show sign-in":"Skip sign-in"));}
function render(){const root=$("#app");const ms=$(".main")?.scrollTop||0,ml=$(".main")?.scrollLeft||0,ps=$(".pane")?.scrollTop||0;root.replaceChildren(Demo());
 if(!state.signed)root.append(SignIn());else{const pane=Pane();const main=h("main",{class:"main"},state.view==="flow"?[Consts(),Canvas()]:state.view==="results"?Results():Stats());root.append(h("div",{class:"app"+(pane?" haspane":"")},Menu(),main,pane));if(state.lastView===state.view){main.scrollTop=ms;main.scrollLeft=ml;}state.lastView=state.view;if(pane)pane.scrollTop=ps;const sn=$(".node.sel");if(sn&&state.scrollSel){sn.scrollIntoView({block:"nearest",inline:"nearest"});}state.scrollSel=false;}
 if(state.toast)root.append(h("div",{class:"toast",role:"status"},state.toast));
 if(state.focusQ){const q=$("input[type=search]");if(q){q.focus();q.setSelectionRange(99,99);}state.focusQ=false;}
 if(state.focus){const e=document.getElementById(state.focus);if(e){e.focus();e.setSelectionRange(99,99);}state.focus=null;}}
addEventListener("keydown",e=>{if((e.key==="Delete"||e.key==="Backspace")&&state.selEdge&&!/INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)){e.preventDefault();removeEdge(state.selEdge);}if(e.key==="Escape"&&state.selEdge){state.selEdge=null;render();}});
render();
