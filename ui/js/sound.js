/* Light synthesized UI sounds (WebAudio, no files). Quiet by default; can be switched off in the club office. */
(()=>{let ctx=null,on=true,vol=0.5;try{const s=JSON.parse(localStorage.getItem('cm_sound')||'{}');if(s.on===false)on=false;if(typeof s.vol==='number')vol=s.vol}catch(e){}
const save=()=>{try{localStorage.setItem('cm_sound',JSON.stringify({on,vol}))}catch(e){}};
const AC=()=>{if(!ctx){try{ctx=new (window.AudioContext||window.webkitAudioContext)()}catch(e){return null}}if(ctx.state==='suspended')ctx.resume();return ctx};
function tone(f,t0,d,type='sine',g=0.05,f2){const c=AC();if(!c)return;const o=c.createOscillator(),a=c.createGain();o.type=type;const t=c.currentTime+t0;o.frequency.setValueAtTime(f,t);if(f2)o.frequency.exponentialRampToValueAtTime(f2,t+d);
a.gain.setValueAtTime(0.0001,t);a.gain.exponentialRampToValueAtTime(Math.max(0.0002,g*vol*2),t+0.012);a.gain.exponentialRampToValueAtTime(0.0001,t+d);o.connect(a).connect(c.destination);o.start(t);o.stop(t+d+0.02)}
const S={click:()=>tone(900,0,.05,'sine',.025),tab:()=>tone(660,0,.07,'triangle',.035),
ok:()=>{tone(523,0,.12,'sine',.05);tone(784,.09,.18,'sine',.05)},err:()=>tone(220,0,.18,'triangle',.05,180),
notify:()=>{tone(880,0,.1,'sine',.04);tone(1175,.1,.16,'sine',.035)},
whistle:()=>{tone(2600,0,.22,'sine',.035,2300);tone(2600,.26,.34,'sine',.035,2250)},
goal:()=>{[523,659,784,1047].forEach((f,i)=>tone(f,i*.09,.3,'sine',.05))},conceded:()=>{tone(330,0,.25,'triangle',.04);tone(262,.18,.35,'triangle',.04)},
card:()=>tone(1500,0,.08,'square',.012),sub:()=>tone(740,0,.1,'triangle',.03),whistleShort:()=>tone(2500,0,.18,'sine',.03)};
CM.snd=n=>{if(!on||!S[n])return;try{S[n]()}catch(e){}};
CM.soundState=()=>({on,vol});CM.setSound=(o,v)=>{on=o;if(v!=null)vol=v;save();if(on)CM.snd('ok')};
document.addEventListener('click',e=>{const t=e.target.closest&&e.target.closest('button,.chip,.tab,.stab,.li,.row');if(!t||t.disabled)return;CM.snd(t.classList.contains('tab')||t.classList.contains('stab')?'tab':'click')},true);
})();
