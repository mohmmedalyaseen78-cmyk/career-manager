/* Live match screen: pause/resume, speed, substitutions, tactics, formation; same engine as quick/instant. */
(()=>{const {S,$,$$,E,M,ic,POS,api,toast,modal,closeModal,go}=CM;
const EVT={miss:['corner','تسديدة خارج المرمى'],goal:['goal','هدف'],pen_goal:['penalty','هدف من ركلة جزاء'],pen_miss:['penalty','ركلة جزاء ضائعة'],yc:['yellow-card','بطاقة صفراء'],rc:['red-card','بطاقة حمراء'],sub:['substitution','تبديل'],injury:['injury','إصابة'],save:['save-glove','تصدٍّ'],corner:['corner','ركنية']};
let st=null,feed=[],timer=null,speed=1,subOut=null,tab='sub';
async function startMatch(){const r=await api('match/start');if(r.error)return;st=r;feed=[];speed=1;subOut=null;tab='sub';ballY=50;go('match');draw(true);say('مرحباً بكم… المباراة على وشك البدء');
const avg=x=>Math.round(x.on.reduce((a,p)=>a+p.ovr,0)/Math.max(1,x.on.length)),me=r.sides[r.side],op=r.sides[1-r.side];const li=x=>x.on.map(p=>`<div class="pl-row"><span class="pos" style="width:46px">${p.pos}</span><span>${E(p.name)}</span><span class="sp"></span>${CM.ovrC(p.ovr)}</div>`).join('');
modal('قبل المباراة',`<div class="pre"><div class="pt">${E(r.comp||'')}${r.round?' · الجولة '+r.round:''}${r.venue?' · 🏟 '+E(r.venue):''}</div>${r.derby?`<div class="derbyb">🔥 ${E(r.derby)} — مباراة الكبار، الأعصاب مشدودة والمفاجآت واردة</div>`:''}<div class="pv"><b>${E(me.club)}</b><span>ضد</span><b>${E(op.club)}</b></div>${r.style&&r.style[1-r.side]?`<div class="muted" style="text-align:center;padding:4px">خطة الخصم المتوقعة: ${E(r.style[1-r.side])}</div>`:''}${talkHtml('كلمتك للاعبين قبل المباراة')}<div class="cols"><div class="card" style="padding:10px"><div class="muted">تشكيلتك · متوسط <b class="num">${avg(me)}</b></div>${li(me)}</div><div class="card" style="padding:10px"><div class="muted">الخصم · متوسط <b class="num">${avg(op)}</b></div>${li(op)}</div></div></div>`,[{t:'انطلاق المباراة',pri:1,f:async()=>{await sendTalk();closeModal();CM.snd('whistle');if(CM.crowd)CM.crowd(true);play()}},{t:'تعديل الخطة أولاً',f:()=>{closeModal();if(CM.crowd)CM.crowd(true)}}],{w:760});bindTalk()}
const pick=(a,k)=>a[Math.abs(k)%a.length];
const TALKS=[['calm','هادئة','اهدأوا والعبوا كما تدربتم: تقلّ المفاجآت'],['fire','نارية','أثبتوا أنفسكم! تنفع الفريق الأضعف أو المتأخر وقد تُرهق المتفوق'],['trust','ثقة','أنتم الأفضل: تنفع عندما تكون المعنويات عالية']];
const talkHtml=t=>`<div class="muted" style="padding:6px 0 2px">${t}</div><div class="seg" id="talk">${TALKS.map(([k,n,d],i)=>`<button class="btn sm ${i===0?'pri':''}" data-k="${k}" title="${d}">${n}</button>`).join('')}</div><div class="muted" id="talkd" style="font-size:12px;min-height:18px">${TALKS[0][2]}</div>`;
const bindTalk=()=>{window._talk='calm';$$('#talk button').forEach(b=>b.onclick=()=>{window._talk=b.dataset.k;$$('#talk button').forEach(x=>x.classList.toggle('pri',x===b));$('#talkd').textContent=TALKS.find(t=>t[0]===b.dataset.k)[2]})};
const sendTalk=async()=>{if(window._talk)await api('match/act',{act:'talk',kind:window._talk,from:st.n_events});window._talk=null};
function comment(e,m){const me=e.side===m.side,N=e.name?E(e.name):'اللاعب',N2=e.name2?E(e.name2):'',club=m.sides[e.side]?m.sides[e.side].club:'',k=e.minute*7+(e.name||'').length;
const T={goal:me?[`⚽ هدف!! ${N} يسكنها الشباك${N2?' بعد تمريرة من '+N2:''}!`,`⚽ جوووول! ${N} يضع ${club} في المقدمة!`,`⚽ لا يُصدَّق! ${N} يسدد ويسجل!`]:[`⚽ هدف على ${m.sides[m.side].club}… ${N} يسجل لـ${club}`,`⚽ ${N} يعاقبكم! الشباك تهتز`],
pen_goal:[`🎯 ${N} يسدد ركلة الجزاء بثقة ويسجل!`],pen_miss:[`😱 ${N} يضيّع ركلة الجزاء!`],
save:[`🧤 ${N2||'الحارس'} يتصدى لتسديدة ${N}!`,`🧤 تصدٍّ رائع من ${N2||'الحارس'}!`,`🧤 ${N} يسدد وحارس المرمى في المكان المناسب`],
miss:[`${N} يسدد… لكن الكرة تعلو العارضة!`,`${N} يحاول من بعيد والكرة تمر بجوار القائم`,`فرصة ضائعة لـ${N}!`],
yc:[`🟨 بطاقة صفراء بحق ${N}`],rc:[`🟥 طرد! ${N} يغادر الملعب`],injury:[`🚑 ${N} يسقط على الأرض… يبدو أنها إصابة`],sub:[`🔄 تبديل في ${club}`]};
return pick(T[e.type]||[''],k)}
const FILL=['الفريقان يتبادلان الاستحواذ في وسط الملعب','ضغط عالٍ ومحاولات لبناء الهجمة','اللاعبون يتحركون بحثاً عن مساحة','الجمهور يشجع بحماس','إيقاع المباراة يرتفع','تمريرات قصيرة وصبر في البناء','محاولة للتسلل خلف الدفاع'];
function say(t){const c=$('#cmt');if(!c)return;c.classList.remove('pop');void c.offsetWidth;c.textContent=t;c.classList.add('pop')}
function evLine(e){const t=EVT[e.type]||['whistle',e.type];const mine=(e.side===st.side);const nm=e.name?E(e.name):'';const n2=e.name2?(e.type==='sub'?` ← ${E(e.name2)}`:` (صناعة ${E(e.name2)})`):'';
const n3=e.type==='save'?(e.name2?` ${E(e.name2)} يتصدى لتسديدة`:''):n2;
return `<div class="evr ${mine?'me':''}"><span class="mm num">${e.minute}'</span><i class="ev ev-${t[0]}" style="zoom:.6"></i><span>${e.type==='save'?'تصدٍّ'+(e.name2?' من '+E(e.name2):'')+' بعد تسديدة '+nm:t[1]+' '+nm+n3}</span></div>`}
function draw(full){const m=st,me=m.sides[m.side],op=m.sides[1-m.side];const H=m.sides[0],A=m.sides[1];
const el=$('#match');
if(full||!el.dataset.ready){el.dataset.ready=1;el.innerHTML=`<div class="mh" style="position:relative"><div class="mn num" id="mn"></div><div class="tm" id="hn"></div><div class="sc num" id="sc"></div><div class="tm" id="an"></div><div class="cmtx" id="cmt"></div></div>
<div class="mbody"><div class="card" style="display:flex;flex-direction:column;min-height:0"><div class="ch"><h3>أحداث المباراة</h3></div><div class="feed" id="feed" style="flex:1"></div></div>
<div class="card" style="display:flex;flex-direction:column;min-height:0"><div class="sub" style="margin:0 10px"><button class="stab" data-t="sub">التبديلات</button><button class="stab" data-t="tac">الخطة</button><button class="stab" data-t="stat">الإحصاءات</button></div><div id="mp" class="scroll" style="flex:1;padding:6px"></div></div>
<div class="card" style="display:flex;flex-direction:column;min-height:0"><div class="ch"><h3>الملعب</h3></div><div class="pitchw" id="onp" style="flex:1"><div class="pitch" id="pt0"><div id="prows"></div><div class="ball" id="ball"></div></div></div></div></div>
<div class="mctl" id="ctl"></div>`;
$$('.stab',el).forEach(b=>b.onclick=()=>{tab=b.dataset.t;panel()})}
$('#hn').textContent=H.club;$('#an').textContent=A.club;$('#sc').textContent=`${m.score[1]} - ${m.score[0]}`;
$('#mn').textContent=(m.finished?'انتهت المباراة':m.half?'استراحة الشوط':`الدقيقة ${m.minute}`)+(m.venue?' · 🏟 '+m.venue:'');
$('#feed').innerHTML=feed.slice().reverse().map(evLine).join('')||'<div class="muted" style="padding:14px">لم تبدأ الأحداث بعد.</div>';
$$('.stab',el).forEach(b=>b.classList.toggle('on',b.dataset.t===tab));
{const G={GK:0,DEF:1,MID:2,ATT:3},grp=p=>{const x=String(p.pos);return x==='GK'?0:/B$|^CB|^LB|^RB|^LWB|^RWB|DEF/.test(x)?1:/M$|^CM|^CDM|^CAM|^LM|^RM|MID/.test(x)?2:3};
const rows=[[],[],[],[]];me.on.forEach(p=>rows[grp(p)].push(p));
$('#prows').innerHTML=rows.slice().reverse().map(r=>`<div class="prow">${r.map(p=>`<div class="pdot"><i>${p.ovr}</i><span>${E((p.name||'').split(' ').slice(-1)[0])}</span></div>`).join('')}</div>`).join('')}
panel();ctl()}
function panel(){const m=st,me=m.sides[m.side],op=m.sides[1-m.side],p=$('#mp');
$$('#match .stab').forEach(b=>b.classList.toggle('on',b.dataset.t===tab));
if(tab==='stat'){const a=m.sides[0].stats,b=m.sides[1].stats;const row=(l,k,f=x=>x)=>`<div class="stat"><b class="num">${f(b[k])}</b><span>${l}</span><b class="num">${f(a[k])}</b></div>`;
p.innerHTML=row('التسديدات','shots')+row('على المرمى','on_target')+row('الأهداف المتوقعة','xg')+row('الركنيات','corners')+row('الأخطاء','fouls')+row('البطاقات الصفراء','yc')+row('التصديات','saves')}
else if(tab==='tac'){const t=me.tactics;p.innerHTML=`<div class="fld"><label>التشكيل</label><select class="inp" id="mf">${m.formations.map(f=>`<option value="${f}">${CM.fl(f)}</option>`).join('')}</select></div><div class="fld"><label>العقلية</label><select class="inp" id="mt"><option value="defensive">دفاعية</option><option value="balanced">متوازنة</option><option value="attacking">هجومية</option></select></div><div class="fld"><label>خط الدفاع</label><select class="inp" id="mln"><option value="low">منخفض</option><option value="normal">متوسط</option><option value="high">مرتفع</option></select></div><div class="fld"><label>الضغط</label><div class="sl"><input type="range" id="mpr" min="0" max="100" value="${t.pressing}"><span class="num">${t.pressing}</span></div></div><div class="fld"><label>الإيقاع</label><div class="sl"><input type="range" id="mtp" min="0" max="100" value="${t.tempo}"><span class="num">${t.tempo}</span></div></div>`;
$('#mt').value=t.mentality;const act=async b=>{pause();const r=await api('match/act',Object.assign({act:'tactics',from:st.n_events},b));if(!r.error){merge(r);draw()}};
$('#mln').value=t.line||'normal';$('#mln').onchange=e=>act({line:e.target.value});$('#mt').onchange=e=>act({mentality:e.target.value});$('#mpr').onchange=e=>act({pressing:+e.target.value});$('#mtp').onchange=e=>act({tempo:+e.target.value});
$('#mf').onchange=async e=>{pause();const r=await api('match/act',{act:'formation',formation:e.target.value,from:st.n_events});if(!r.error){merge(r);toast(r.result==='ok'?'تم تغيير التشكيل':'لا يمكن تغيير التشكيل الآن',r.result!=='ok');draw()}}}
else{const left=m.max_subs-me.subs;p.innerHTML=`<div class="muted" style="padding:6px 10px">التبديلات المتبقية: <b class="num">${left}</b> — اختر لاعباً من الملعب ثم بديله من الاحتياط</div><div class="cols" style="gap:6px"><div>${me.on.map(x=>`<div class="pl-row ${subOut===x.id?'sel':''}" data-o="${x.id}"><span class="pos" style="width:46px">${x.pos}</span><span>${E(x.name)}</span><span class="sp"></span><span class="muted num">${x.fit}%</span></div>`).join('')}</div><div>${me.bench.map(x=>`<div class="pl-row" data-i="${x.id}"><span class="pos" style="width:46px">${x.pos}</span><span>${E(x.name)}</span><span class="sp"></span>${CM.ovrC(x.ovr)}</div>`).join('')}</div></div>${me.vacant?'<div class="msg warn">مركز شاغر بعد إصابة — اختر بديلاً من الاحتياط لملئه.</div>':''}`;
$$('[data-o]',p).forEach(r=>r.onclick=()=>{subOut=+r.dataset.o;panel()});
$$('[data-i]',p).forEach(r=>r.onclick=async()=>{if(me.vacant&&!subOut){const q=await api('match/act',{act:'fill',in:+r.dataset.i,from:st.n_events});if(!q.error){merge(q);draw()}return}
if(!subOut){toast('اختر اللاعب الذي سيخرج أولاً',true);return}pause();const q=await api('match/act',{act:'sub',out:subOut,in:+r.dataset.i,from:st.n_events});if(q.error)return;if(q.result!=='ok'){toast({no_substitutions_left:'استنفدت التبديلات',goalkeeper_swap_needs_goalkeeper:'حارس المرمى لا يُبدَّل إلا بحارس',in_player_unavailable:'اللاعب غير متاح'}[q.result]||'تعذّر التبديل',true)}else subOut=null;merge(q);draw()})}}
function merge(r){const keep=feed,old=st;st=r;feed=keep.concat(r.events||[]);
(r.events||[]).forEach(e=>{const mine=e.side===r.side;if(e.type==='goal'||e.type==='pen_goal')CM.snd(mine?'goal':'conceded');else if(e.type==='yc'||e.type==='rc')CM.snd('card');else if(e.type==='sub')CM.snd('sub');else if(e.type==='injury')CM.snd('err')});
if(old&&((r.half&&!old.half)||(r.finished&&!old.finished)))CM.snd('whistle');
const ev=r.events||[];ev.forEach(e=>{if(e.type==='goal'||e.type==='pen_goal')goalFx(e,r)});
moveBall(ev,r,old);
const key=ev.filter(e=>!['sub'].includes(e.type)).pop();
if(key)say(comment(key,r));else if(!r.finished&&(r.minute%4===0))say(pick(FILL,r.minute));
if(r.finished)say('أطلق الحكم صافرة النهاية!');else if(r.half&&!(old&&old.half))say('الحكم يعلن نهاية الشوط الأول');
if(key&&['save','miss','pen_miss'].includes(key.type))CM.swell&&CM.swell(.6);
if(r.finished&&CM.crowd)CM.crowd(false)}
let ballY=50,ballX=50;
function moveBall(ev,r,old){const b=$('#ball');if(!b)return;const me=r.side;let y,x=15+Math.random()*70;
const last=ev.filter(e=>['goal','pen_goal','save','miss','pen_miss'].includes(e.type)).pop();
if(last){const mineAtt=last.side===me;y=mineAtt?(['goal','pen_goal'].includes(last.type)?4:12):(['goal','pen_goal'].includes(last.type)?96:88);x=last.type==='goal'?50:30+Math.random()*40}
else{const a=r.sides[me].stats,o=r.sides[1-me].stats;const bias=(a.shots+a.corners*.5+1)/(a.shots+a.corners*.5+o.shots+o.corners*.5+2);y=Math.max(12,Math.min(88,ballY+(Math.random()-.5)*34+(.5-bias)*10))}
ballY=y;ballX=x;b.style.top=y+'%';b.style.left=x+'%'}
let fxT=null;function goalFx(e,r){const mine=e.side===r.side;const el=$('#match');let g=$('#goalfx');if(!g){g=document.createElement('div');g.id='goalfx';el.appendChild(g)}
g.className=mine?'mine':'opp';g.innerHTML=`<div class="gf1">${mine?'هدف!':'هدف للخصم'}</div><div class="gf2">${E(e.name||'')} <span class="num">${e.minute}'</span></div><div class="gf3">${E(r.sides[e.side].club)} ${r.score[1]} - ${r.score[0]}</div>`.replace(`${r.score[1]} - ${r.score[0]}`,`<span class="num">${r.score[1]} - ${r.score[0]}</span>`);
g.style.display='flex';CM.swell&&CM.swell(1);clearTimeout(fxT);fxT=setTimeout(()=>{g.style.display='none'},mine?2600:1800)}
function ctl(){const m=st,c=$('#ctl');
if(m.finished){c.innerHTML=`<button class="btn pri" id="fin">${ic('check')}إنهاء المباراة وعرض التقرير</button>`;$('#fin').onclick=finish;return}
c.innerHTML=`<button class="btn pri" id="pp">${timer?ic('pause')+'إيقاف مؤقت':ic('play')+'تشغيل'}</button><button class="btn" id="e1">حتى الحدث التالي</button><button class="btn" id="m5">+5 دقائق</button><button class="btn" id="hf">${m.minute<45?'حتى الاستراحة':'حتى النهاية'}</button><button class="btn" id="en">${ic('next')}إنهاء فوري</button><span style="flex:1"></span><label class="muted">السرعة</label><select class="inp" id="sp">${[['1','عادية'],['2','سريعة'],['4','أسرع']].map(([v,t])=>`<option value="${v}" ${+v===speed?'selected':''}>${t}</option>`).join('')}</select>`;
$('#pp').onclick=()=>timer?pause():play();$('#e1').onclick=()=>step({mode:'event'});$('#m5').onclick=()=>step({mode:'min',minutes:5});$('#hf').onclick=()=>step({mode:'half'});$('#en').onclick=()=>{pause();step({mode:'end'})};$('#sp').onchange=e=>{speed=+e.target.value;if(timer){pause();play()}}}
async function step(b){pause();const r=await api('match/advance',Object.assign({from:st.n_events},b));if(r.error)return;merge(r);draw()}
function play(){if(timer)return;const tick=async()=>{if(!timer)return;const r=await api('match/advance',{mode:'min',minutes:1,from:st.n_events});if(r.error||!timer){pause();return}merge(r);draw();if(st.finished||st.half&&st.minute===45&&false){pause();return}
const goalish=(r.events||[]).some(e=>['goal','pen_goal','rc','injury'].includes(e.type));if(st.minute===45&&st.half){pause();modal('استراحة الشوط',`<div>غيّر التبديلات والخطة ثم اختر كلمتك للاعبين:</div>${talkHtml('كلمة الاستراحة')}`,[{t:'العودة للمباراة',pri:1,f:async()=>{await sendTalk();closeModal()}}],{w:520});bindTalk();return}
if(st.minute<70)window._km=0;
if(st.minute>=75&&!window._km&&Math.abs(st.score[0]-st.score[1])<=1&&st.minute<88){window._km=1;pause();const lead=st.score[st.side]-st.score[1-st.side];modal('اللحظة الحاسمة — الدقيقة '+st.minute,`<div style="line-height:1.9">${lead>0?'تتقدم بفارق هدف واحد':lead<0?'تتأخر بهدف واحد':'التعادل قائم'} وقد بقي القليل. ماذا تفعل؟</div>`,[{t:'هجوم شامل',pri:1,f:async()=>{closeModal();await api('match/act',{act:'tactics',mentality:'attacking',line:'high',tempo:75,pressing:75,from:st.n_events});toast('هجوم شامل! احذر المرتدات');play()}},{t:'حافظ على النتيجة',f:async()=>{closeModal();await api('match/act',{act:'tactics',mentality:'defensive',line:'low',tempo:35,pressing:35,from:st.n_events});toast('تراجع ودفاع منظم');play()}},{t:'استمر كما أنت',f:()=>{closeModal();play()}}],{w:480});return}
timer=setTimeout(tick,(goalish?2800:600)/speed)};timer=setTimeout(tick,50);ctl()}
function pause(){if(timer){clearTimeout(timer);timer=null;ctl()}}
async function finish(){const r=await api('match/commit');if(r.error)return;S.home=r.home;const rp=r.report;go('game');
modal('تقرير المباراة',`<div style="text-align:center"><div style="display:flex;justify-content:center;gap:16px;align-items:center"><b style="width:180px;text-align:right">${E(rp.home)}</b><b class="num big" style="font-size:42px">${rp.score[1]} - ${rp.score[0]}</b><b style="width:180px;text-align:left">${E(rp.away)}</b></div></div>
${(()=>{const h=feed.filter(e=>['goal','pen_goal','pen_miss','rc'].includes(e.type));return h.length?`<div class="card" style="padding:10px;margin-top:12px"><h3 style="padding:0 0 6px">أبرز اللحظات</h3>${h.map(e=>`<div class="evr"><span class="mm num">${e.minute}'</span><span>${({goal:'⚽ هدف',pen_goal:'🎯 هدف من ركلة جزاء',pen_miss:'😱 ركلة جزاء ضائعة',rc:'🟥 طرد'})[e.type]} — ${E(e.name||'')} (${E(st.sides[e.side].club)})</span></div>`).join('')}</div>`:''})()}
<div class="cols" style="margin-top:14px"><div class="card" style="padding:12px"><h3 style="padding:0 0 6px">أبرز اللاعبين</h3>${rp.top.map(p=>`<div class="pl-row"><b>${E(p.name)}</b><span class="sp"></span>${p.goals?`⚽${p.goals} `:''}${p.assists?`🅰${p.assists} `:''}<span class="ovr num h">${p.rating}</span></div>`).join('')}<div class="muted" style="padding-top:8px">رجل المباراة: ${E(rp.motm||'—')}</div></div>
<div class="card" style="padding:12px"><h3 style="padding:0 0 6px">الإحصاءات</h3>${(()=>{const a=rp.team_stats[0],b=rp.team_stats[1];const row=(l,k,f=x=>x)=>`<div class="stat"><b class="num">${f(b[k])}</b><span>${l}</span><b class="num">${f(a[k])}</b></div>`;return row('الاستحواذ','possession',x=>x+'%')+row('التسديدات','shots')+row('على المرمى','on_target')+row('الأهداف المتوقعة','xg')+row('الركنيات','corners')+row('الأخطاء','fouls')})()}</div></div>`,[{t:'متابعة',pri:1,f:()=>{closeModal();CM.render()}}],{w:760});CM.render()}
Object.assign(CM,{startMatch})})();
