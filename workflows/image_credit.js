// TrendHot 이미지·출처 추출기 (순수 함수, n8n Code 노드에 그대로 붙여넣기 가능)
// 입력: html(문자열), host. 출력: 후보 사진 목록(최대 3) + 각 사진의 출처 판정.
const clean = s => String(s||'').replace(/<[^>]+>/g,' ').replace(/&nbsp;/g,' ').replace(/&ldquo;|&rdquo;/g,'"').replace(/&lsquo;|&rsquo;/g,"'").replace(/&hellip;/g,'…').replace(/&amp;/g,'&').replace(/\s+/g,' ').trim();
const BAD_IMG = /(\/c\/\d+x\d+\/|\/svc\/desking\/|cdn\.nc\.press\/image\/|default[-_]?user|profile|logo|banner|icon|sprite|\.svg|\.gif(\?|$)|\/ad[s]?\/)/i;
const WIRE = /(연합뉴스|뉴시스|뉴스1|news1|yonhap|getty|gettyimages|reuters|afp|ap\s?photo|epa|shutterstock|엑스포츠|OSEN|일간스포츠|스포츠조선|스포츠서울|스타뉴스|텐아시아\s?DB|한경\s?DB|매일경제|경향신문|뉴스컬처)/i;
const SNS = /(SNS|인스타그램|유튜브|엑스\(|트위터|틱톡|페이스북|갈무리|캡처|방송\s?화면|방송\s?캡처)/;

function bodyOf(html, host){
  html = String(html||'').replace(/<script[\s\S]*?<\/script>/gi,'').replace(/<style[\s\S]*?<\/style>/gi,'').replace(/<!--[\s\S]*?-->/g,'');
  const sel = {'tenasia.co.kr':/id=["']article-body["']/, 'sports.khan.co.kr':/id=["']articleBody["']/, 'mk.co.kr':/class=["'][^"']*news_cnt_detail_wrap/, 'nc.press':/id=["']article-view-content-div["']/}[host];
  const m = sel && html.search(sel);
  return (m>0) ? html.slice(m) : html;
}

function imgCandidates(html, host){
  const body = bodyOf(html, host), out = [], seen = new Set();
  const re = /<img\b[^>]*>/gi; let m;
  while ((m = re.exec(body))) {
    const tag = m[0];
    const src = (tag.match(/\b(?:data-src|src)=["']([^"']+)["']/i)||[])[1]; if(!src||!/^https?:/i.test(src)) continue;
    if (BAD_IMG.test(src) || seen.has(src)) continue;
    const w = +((tag.match(/\bwidth=["']?(\d+)/i)||[])[1]||0); if (w && w<200) continue;
    seen.add(src);
    const alt = clean((tag.match(/\balt=["']([^"']*)["']/i)||[])[1]||'');
    const tail = body.slice(m.index+tag.length, m.index+tag.length+900);
    const fig = (tail.match(/^[\s\S]{0,300}?<figcaption[^>]*>([\s\S]*?)<\/figcaption>/i)||[])[1];
    const box = (tail.match(/^[\s\S]{0,300}?class=["'][^"']*(?:caption|cap_|photo_desc|art_photo|desc)[^"']*["'][^>]*>([\s\S]*?)<\/(?:div|p|span|figcaption)>/i)||[])[1];
    const caption = clean(fig||box||'') || (/^사진\s?설명$/.test(alt)?'':alt);
    out.push({url: src.replace(/^http:/,'https:'), caption, order: out.length});
  }
  return out;
}

// 캡션 → 출처 이름. 못 찾으면 null.
function creditFromCaption(cap){
  cap = clean(cap); if(!cap) return null;
  let m = cap.match(/(?:사진\s?(?:제공|출처)?|포토|Photo(?:\s?credit)?)\s?[=:：]\s?([^.|]+?)\s*$/i) || cap.match(/(?:사진\s?(?:제공|출처)?|포토|Photo(?:\s?credit)?)\s?[=:：]\s?([^.|]+)/i);
  if (m) return {name: m[1].trim(), step: SNS.test(m[1]) ? 4 : 1};
  // 캡션이 출처 이름뿐인 경우: 'VENDOR PRODUCTION', '플레디스엔터테인먼트'
  if (cap.length<=40 && !/[.!?。]$/.test(cap) && !/[다요]$/.test(cap)) {
    if (/^[A-Z0-9][A-Z0-9 &.'-]{3,38}$/.test(cap) && /[A-Z]{3,}/.test(cap)) return {name:cap, step:1};
    if (/(엔터테인먼트|엔터|뮤직|프로덕션|레이블|스튜디오|컴퍼니|미디어|Entertainment|Music|Production|Records|Label|Studio|Company|Media)$/i.test(cap)) return {name:cap, step:1};
  }
  m = cap.match(/(?:^|[.\s])([^.\s][^.]{0,24}?)\s?제공\s*$/);            // "… 빅히트 뮤직 제공"
  if (m) return {name: m[1].trim().replace(/^.*\.\s*/,''), step: 1};
  const last = cap.split(/\.\s+/).pop().trim();                           // mk: "… 장면. 넷플릭스"
  if (cap.includes('. ') && last.length>=2 && last.length<=14 && !/[다요]$/.test(last)) return {name:last, step:1};
  return null;
}
// 본문 속 "사진=OOO" (2단계)
function creditFromBody(html, host){
  const t = clean(bodyOf(html, host)); const r = [...t.matchAll(/사진\s?=\s?([가-힣A-Za-z0-9&·\s]{2,20}?)(?=\s[가-힣\[]|$|\.|\|)/g)].map(x=>x[1].trim());
  return r.length ? {name:r[0], step:2} : null;
}
// 최종 판정: 사진 1장 → {ok, credit, step, reason}
function judge(c, html, host, registry){
  const f = creditFromCaption(c.caption) || creditFromBody(html, host);
  if (!f) return {ok:false, reason:'NO_CREDIT'};
  if (WIRE.test(f.name) && !/제공$/.test(c.caption)) return {ok:false, reason:'WIRE_OR_OUTLET_CREDIT:'+f.name};
  if (/DB$|\bDB\b/.test(f.name)) return {ok:false, reason:'OUTLET_ARCHIVE:'+f.name};
  return {ok:true, step:f.step, name:f.name, credit:'사진='+f.name, creditEn:'Photo: '+((registry&&registry[f.name])||f.name)};
}
function pick(html, host, registry, ogImage){
  const cands = imgCandidates(html, host).slice(0,3);
  if (ogImage && !cands.some(c=>c.url===ogImage) && cands.length<3) cands.push({url:ogImage, caption:'', order:99});
  const tried = cands.map(c=>({url:c.url, caption:c.caption, ...judge(c, html, host, registry)}));
  return {chosen: tried.find(t=>t.ok)||null, tried};
}
if (typeof module!=='undefined') module.exports = {imgCandidates, creditFromCaption, creditFromBody, judge, pick, clean};
