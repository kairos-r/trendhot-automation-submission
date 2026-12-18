#!/usr/bin/env python3
"""
build_workflow_m.py - Workflow M 빌드 스크립트 (Telegram 수동 요청)

[개요]
Workflow A(자동 모드)를 기반으로 Telegram 수동 요청 워크플로우를 생성합니다.
관리자가 Telegram에서 `/아티스트명` 명령을 보내면 해당 아티스트의
최신 뉴스를 수동으로 처리합니다.

[원칙]
- Workflow A, B의 원본 JSON은 절대 수정하지 않음
- 이 스크립트는 A를 읽어서 새 파일로 출력만 함

[주요 수정사항]
1. 스케줄 트리거 → Telegram 웹훅 트리거로 교체
2. 자동 후보 선택 → 수동 아티스트 지정 로직 추가
3. Telegram 인박스 테이블과 연동 (PostgreSQL)
4. 명령 파싱: /지디, /GD 등 한글/영문 아티스트명 지원

[사용법] python3 build_M.py <Workflow A JSON 경로> <출력 JSON 경로>

Build workflow M (Telegram manual request: /지디, /GD ...) from the shipped A final (46).
Principle 1: A (46) and B (43) are NEVER modified. This script only READS 46 and writes a new file.
"""
import json, sys, uuid, copy

SRC, OUT = sys.argv[1], sys.argv[2]
wf = json.load(open(SRC))
nodes = wf['nodes']
conn = wf['connections']
N = {n['name']: n for n in nodes}


def uid():
    return str(uuid.uuid4())


def patch(name, old, new, count=1):
    code = N[name]['parameters']['jsCode']
    found = code.count(old)
    assert found == count, f'{name}: anchor found {found}x (expected {count}): {old[:70]!r}'
    N[name]['parameters']['jsCode'] = code.replace(old, new)


def add(node):
    node.setdefault('id', uid())
    nodes.append(node)
    N[node['name']] = node
    return node


def link(src, dst, out=0, ins=0):
    c = conn.setdefault(src, {'main': []})
    while len(c['main']) <= out:
        c['main'].append([])
    c['main'][out].append({'node': dst, 'type': 'main', 'index': ins})


def unlink_all(src):
    conn.pop(src, None)


def remove_node(name):
    nodes[:] = [n for n in nodes if n['name'] != name]
    N.pop(name, None)
    conn.pop(name, None)
    for s, c in list(conn.items()):
        for outs in c.get('main', []):
            outs[:] = [t for t in outs if t['node'] != name]


PG_CRED = copy.deepcopy(N['CP2_AtomicClaim']['credentials'])
TG_CRED = copy.deepcopy(N['CP5_StopNotice']['credentials'])
OPENAI_CRED = copy.deepcopy(N['CP5_CreditEnSearch']['credentials'])

# ---------------------------------------------------------------- 1. remove A's own triggers / contexts
for nm in ['Schedule Trigger', 'Manual_Draft_Test', 'ManualArticle_Trigger', 'CP0_ManualContext', 'CP0_AutoContext']:
    remove_node(nm)
# Detached legacy nodes (unreachable in A as well): Buffer posting and loose SQL. M must not carry SNS-sending leftovers.
for nm in ['Code_BufferPrep', 'HTTP_BufferPost', 'Execute a SQL query', 'Postgres_WriteDraft',
           'Wait_Buffer1Delay', 'Code_BufferPrep2', 'HTTP_BufferPost2']:
    remove_node(nm)

# ---------------------------------------------------------------- 2. policy: manual look-back 7 days
patch('CP0_EditorialPolicy', 'manualFallbackLookbackHours:48,', 'manualFallbackLookbackHours:168,')

# ---------------------------------------------------------------- 3. feed gate: empty RSS is allowed in manual mode (web search may still supply articles)
patch('CP0_MusicFeedGate',
      "if(!normalizedFeedItems.length)throw new Error('TH4_NO_VALID_MUSIC_FEED_ITEMS: check the four RSS outputs and dates');",
      "if(!normalizedFeedItems.length&&!manual)throw new Error('TH4_NO_VALID_MUSIC_FEED_ITEMS: check the four RSS outputs and dates');")

# ---------------------------------------------------------------- 4. manual pool: RSS + verified web-search items, alias terms, graceful empty result
patch('CPM_PrepareManualPool',
      "const rssItems=$('CP0_MusicFeedGate').first().json.normalizedFeedItems.map(json=>({json}));",
      """const vp=($('Code_M_VerifyPages').first().json)||{};
const searchItems=Array.isArray(vp.searchItems)?vp.searchItems:[];
const searchStatus=vp.searchStatus||{};
const feedItems=Array.isArray($('CP0_MusicFeedGate').first().json.normalizedFeedItems)?$('CP0_MusicFeedGate').first().json.normalizedFeedItems:[];
const rssItems=[...feedItems,...searchItems].map(json=>({json}));
const searchTerms=(Array.isArray(ctx.searchTerms)&&ctx.searchTerms.length?ctx.searchTerms:[query]).map(t=>String(t).normalize('NFKC').trim()).filter(Boolean);""")
patch('CPM_PrepareManualPool',
      "const queryTokens=normalize(query).match(/[\\p{L}\\p{N}]{2,}/gu)||[normalize(query)];",
      """const queryTokens=normalize(query).match(/[\\p{L}\\p{N}]{2,}/gu)||[normalize(query)];
function matchOneTerm(textNorm,term){
  const t=normalize(term);
  if(/^[a-z0-9][a-z0-9 \\-]*$/.test(t)){
    const esc=t.replace(/[.*+?^${}()|[\\]\\\\]/g,'\\\\$&').replace(/[ \\-]+/g,'[\\\\s\\\\-]?');
    return new RegExp('(?<![a-z0-9])'+esc+'(?![a-z0-9])').test(textNorm);
  }
  const toks=t.match(/[\\p{L}\\p{N}]{2,}/gu)||[t];
  return toks.every(x=>textNorm.includes(x));
}
function matchesTerms(textNorm){return searchTerms.some(t=>matchOneTerm(textNorm,t));}
function dedupeKey(raw){
  const m=String(raw||'').trim().match(/^https:\\/\\/([^/?#]+)([^?#]*)(?:\\?([^#]*))?/i);
  if(!m) return String(raw||'');
  const q=(m[3]||'').split('&').filter(Boolean).filter(p=>!/^(utm_[^=]*|fbclid|gclid|ref)=/i.test(p)).sort().join('&');
  return m[1].toLowerCase().replace(/^www\\./,'')+((m[2]||'/').replace(/\\/$/,'')||'/')+(q?'?'+q:'');
}""")
patch('CPM_PrepareManualPool',
      "}).filter(p=>p.title&&queryTokens.every(t=>normalize(p.title+' '+p.snippet).includes(t)));",
      "}).filter(p=>p.title&&matchesTerms(normalize(p.title+' '+p.snippet)));")
# An RSS item that does not name the person must not "use up" the URL before the body-verified copy of the same article is seen,
# so the duplicate key is recorded only AFTER the person match. Items verified by reading the article body carry termVerified=true.
patch('CPM_PrepareManualPool',
      " if(!title||!link||seen.has(link)) continue;\n seen.add(link);",
      " if(!title||!link||seen.has(dedupeKey(link))) continue;")
patch('CPM_PrepareManualPool',
      " const matched=queryTokens.every(t=>hay.includes(t));\n if(!matched) continue;\n\n if(publishedExact.has(compact(title))) continue;",
      " const matched=(j.termVerified===true)||matchesTerms(hay);\n if(!matched) continue;\n seen.add(dedupeKey(link));\n\n if(publishedExact.has(compact(title))){usedSkipped.push(title);continue;}")
patch('CPM_PrepareManualPool',
      " if(wpPosts.some(p=>String(p.json.content?.raw||p.json.content?.rendered||'').includes(link))) continue;",
      " if(wpPosts.some(p=>String(p.json.content?.raw||p.json.content?.rendered||'').includes(link))){usedSkipped.push(title);continue;}")
patch('CPM_PrepareManualPool',
      "const pool=[];\nconst seen=new Set();",
      "const pool=[];\nconst usedSkipped=[];\nconst seen=new Set();")
patch('CPM_PrepareManualPool',
      "if(!pool.length){\n throw new Error('MANUAL_NO_MATCH_IN_APPROVED_5_RSS_WITHIN_48H');\n}",
      """if(!pool.length){
 return [{json:{noMatch:true,manualQuery:query,feedCount:feedItems.length,searchCount:searchItems.length,searchStatus,usedSkipped:usedSkipped.slice(0,5)}}];
}""")
patch('CPM_PrepareManualPool',
      " intakeMode:'MANUAL_TOPIC',\n manualQuery:query,",
      " intakeMode:'MANUAL_TOPIC',\n usedSkipped:usedSkipped.slice(0,5),\n manualQuery:query,")

# ---------------------------------------------------------------- 5. selection: newest first, and the same exclusion rules as the automatic mode
patch('CP2_SelectCandidates',
      "function sortRanking(arr){\n  return arr.sort((a,b)=>",
      "function sortRanking(arr){\n  if(manual) return arr.sort((a,b)=>a.articleAgeHours-b.articleAgeHours||b.editorialRankScore-a.editorialRankScore);\n  return arr.sort((a,b)=>")
patch('CP2_SelectCandidates',
      "  if(!manual && members.some(x=>BANNED.test(String(x.title||'')+' '+String(x.snippet||'')))) return null;",
      "  if(members.some(x=>BANNED.test(String(x.title||'')+' '+String(x.snippet||'')))) return null; // M: exclusions also apply to manual requests")
patch('CP2_SelectCandidates',
      "  if(!manual && members.some(x=>ORG_ROUNDUP.test(String(x.title||'')+' '+String(x.snippet||'')))) return null;",
      "  if(members.some(x=>ORG_ROUNDUP.test(String(x.title||'')+' '+String(x.snippet||'')))) return null; // M: exclusions also apply to manual requests")
patch('CP7_5_3_FinalScoreGate',
      "function rank(arr){\n  return arr.sort((a,b)=>",
      "function rank(arr){\n  if(manual) return arr.sort((a,b)=>a.articleAgeHours-b.articleAgeHours||b.finalRankScore-a.finalRankScore);\n  return arr.sort((a,b)=>")

patch('CP7_5_3_FinalScoreGate',
      "rank(candidates);\ncandidates.forEach((x,i)=>x.clusterId=`cluster_${i}`);",
      """// M: keep older qualified articles (within 7 days) behind the newest one, so a photo-rule stop can fall through to the next newest article.
if(manual&&primaryQualified.length){
  fallbackAttempted=true;
  fallbackFinal=rank(fallback.map(c=>finalize(c,'FALLBACK_48H')));
  fallbackQualified=chooseQualified(fallbackFinal);
  const have=new Set(candidates.map(x=>x.articleKey));
  candidates=[...candidates,...fallbackQualified.filter(x=>!have.has(x.articleKey))];
}
rank(candidates);
candidates.forEach((x,i)=>x.clusterId=`cluster_${i}`);
const fallbackUsedFinal=manual?Boolean(candidates[0]&&candidates[0].staleFallbackUsed):(fallbackAttempted&&candidates.length>0);""")
patch('CP7_5_3_FinalScoreGate', "  fallbackUsed:fallbackAttempted&&candidates.length>0,", "  fallbackUsed:fallbackUsedFinal,")

# ---------------------------------------------------------------- 6. messages
patch('CP7_BuildTelegramReview',
      "const safeUrl = v => esc(String(v || '').trim());",
      """const safeUrl = v => esc(String(v || '').trim());
const OUTLET_KO={'tenasia.co.kr':'텐아시아','sports.khan.co.kr':'스포츠경향','mk.co.kr':'매일경제','nc.press':'뉴스컬처'};
const pad2=n=>String(n).padStart(2,'0');
const kstFull=ms=>{ const k=new Date(ms+9*3600000); return k.getUTCFullYear()+'-'+pad2(k.getUTCMonth()+1)+'-'+pad2(k.getUTCDate())+' '+pad2(k.getUTCHours())+':'+pad2(k.getUTCMinutes()); };
const kstShort=ms=>kstFull(ms).slice(5);
let mSrc='';
let mDiag='';
try{
  if(claimState.manualQuery){
    // which article was used, when it was published, and how old it is NOW (the draft is written with the same clock)
    const nowMs=Date.now(), pubMs=Date.parse(bundle.sourcePublishedTime||'');
    const okPub=Number.isFinite(pubMs);
    const gapH=okPub?Math.max(0,Math.round((nowMs-pubMs)/3600000)):0;
    const gapTxt=okPub?' ('+(gapH>=24?Math.floor(gapH/24)+'일 ':'')+(gapH%24)+'시간 전)':'';
    const sup=(Array.isArray(bundle.supportSources)?bundle.supportSources:[]).filter(x=>x&&!x.isPrimary&&x.url).slice(0,2);
    mSrc='📰 원문: '+esc(String(bundle.sourceTitle||'').slice(0,60))+'\\n'+safeUrl(bundle.sourceUrl)+'\\n'+
      '원문 게시: '+(okPub?kstFull(pubMs)+' KST':'미확인')+gapTxt+' · 지금: '+kstFull(nowMs)+' KST\\n'+
      (okPub&&gapH>=3?'ℹ️ 원문이 지난 일정을 "예정"이라고 쓴 경우, 글은 과거형(예정이었다)으로 쓰도록 지시했습니다\\n':'')+
      sup.map(x=>'보조: '+esc(String(x.outlet||x.host||''))+(Number.isFinite(Date.parse(x.publishedTime||''))?' '+kstShort(Date.parse(x.publishedTime))+' · ':' · ')+safeUrl(x.url)+'\\n').join('');
    const vs=($('Code_M_VerifyPages').first().json||{}).searchStatus||{};
    const top=(($('CP7_5_3_FinalScoreGate').first().json||{}).diagnosticTop10||[]).slice(0,5);
    const used=(($('CPM_PrepareManualPool').first().json||{}).usedSkipped||[]).slice(0,3);
    const hn={...(vs.hostNewest||{})};
    // articles that came from the RSS feeds are in the pool too, not only the page-verified ones
    for(const q of ((($('CPM_PrepareManualPool').first().json||{}).pool)||[])){ const h=String(q.host||'').toLowerCase().replace(/^www\\./,''); const t=Date.parse(q.pubDate||''); if(h&&Number.isFinite(t)&&(!hn[h]||t>Date.parse(hn[h]))) hn[h]=new Date(t).toISOString(); }
    mDiag='웹 검색: 응답 '+Number(vs.responsesOk||0)+'/'+Number(vs.requests||0)+' · 페이지 확인 '+Number(vs.pagesFetched||0)+' · 통과 '+Number(vs.verified||0)+' (본문 확인 '+Number(vs.verifiedViaBody||0)+')\\n'+
      '매체별 최신 기사: '+Object.keys(OUTLET_KO).map(h=>OUTLET_KO[h]+' '+(hn[h]&&Number.isFinite(Date.parse(hn[h]))?kstShort(Date.parse(hn[h])):'기사 없음')).join(' · ')+'\\n'+
      '후보(최신순):\\n'+top.map((x,i)=>(i+1)+') '+Math.round(Number(x.ageHours||0))+'시간 전 · '+esc(String(x.title||'').slice(0,40))+(x.qualified?'':' ✖ '+esc(String(x.qualificationReason||'')))).join('\\n')+'\\n'+
      (used.length?'이미 글로 만들어 제외: '+used.map(t=>esc(String(t).slice(0,30))).join(' / ')+'\\n':'');
  }
}catch(e){ mSrc=''; mDiag=''; }""")
patch('CP7_BuildTelegramReview',
      "'검색 범위: ' + esc(String(bundle.discoveryWindow || 'PRIMARY_24H')) + '\\n' +",
      "'검색 범위: ' + esc(String(bundle.discoveryWindow || 'PRIMARY_24H')) + '\\n' + '@@M_BLOCK@@' +")
# Telegram allows 4096 characters: the diagnostics are the first thing to drop, the source line is kept.
patch('CP7_BuildTelegramReview',
      "    telegramReviewMessage: qline + message,",
      "    telegramReviewMessage: (()=>{ let full=qline+message; if(!full.includes('@@M_BLOCK@@')) return full; const withAll=full.replace('@@M_BLOCK@@',mSrc+mDiag); if(withAll.length<=4000) return withAll; const srcOnly=full.replace('@@M_BLOCK@@',mSrc+(mDiag?'(진단 생략: 메시지 길이 제한)\\n':'')); return srcOnly.length<=4000?srcOnly:full.replace('@@M_BLOCK@@',(mSrc?'📰 원문: '+safeUrl(bundle.sourceUrl)+'\\n':'')); })(),")
patch('CP7_BuildTelegramReview',
      "(bundle.fallbackUsed ? '⚠️ 24시간 내 적격 기사 없음 → 48시간 fallback\\n' : '')",
      "(bundle.fallbackUsed ? (claimState.manualQuery ? 'ℹ️ 24시간 내 기사 없음 → 최근 7일 이내 기사를 사용했습니다\\n' : '⚠️ 24시간 내 적격 기사 없음 → 48시간 fallback\\n') : '')")
patch('Stop_NoCandidate',
      "const text='ℹ️ 이번 회차는 글을 만들지 않고 건너뜁니다.\\n사유: '",
      "const mq=String(($('CP0_EditorialPolicy').first().json||{}).manualQuery||'');\nconst text='ℹ️ 수동 요청「'+mq+'」: 글을 만들지 않았습니다.\\n사유: '")
patch('Stop_NoCandidate',
      "(WordPress 글은 만들어지지 않았습니다. 다음 회차에 다시 시도됩니다.)",
      "(WordPress 글은 만들어지지 않았습니다. 자동 재시도는 없습니다. 필요하면 다시 요청해 주세요.)")

# ---------------------------------------------------------------- 6b. tense rule: the draft is written days after the source (M uses articles up to 7 days old)
# A uses 24 h articles and is not touched. In M the writer gets the current KST time and must put every already-passed "upcoming" event
# in the past tense. Because the source cannot confirm that the event happened, the wording is "was scheduled for ..." unless a source
# published after the event says it took place.
patch('Code_프롬프트생성',
      "const dateContextRule = 'ABSOLUTE DATES ONLY:",
      """const _tenseRule=(()=>{
  const nowMs=Date.now(), srcMs=Date.parse(source.sourcePublishedTime||'');
  const gapH=Number.isFinite(srcMs)?Math.max(0,(nowMs-srcMs)/3600000):0;
  if(!manualMode) return '';
  const k=new Date(nowMs+9*3600000), p2=n=>String(n).padStart(2,'0');
  const nowKst=k.getUTCFullYear()+'-'+p2(k.getUTCMonth()+1)+'-'+p2(k.getUTCDate())+' '+p2(k.getUTCHours())+':'+p2(k.getUTCMinutes());
  return ' CURRENT TIME: it is now '+nowKst+' KST and the main source is about '+Math.round(gapH)+' hours old. TENSE RULE (titles, body, Quick Facts, Korean AND English): '+
    'compare every date or time that the source describes as upcoming ("will", "plans to", "scheduled", "예정", "오늘 ~한다", "오는") with the current time. '+
    'If that moment is already in the past, write it in the PAST tense and say it was planned, because the source cannot confirm it happened: '+
    'English "was scheduled for 6 p.m. KST on Oct. 27" / "was set to be released on Oct. 27"; Korean "10월 27일 오후 6시(KST)에 발매될 예정이었어요" / "팬 쇼케이스는 같은 날 오후 8시(KST)에 열릴 예정이었어요". '+
    'Use a plain past-tense fact ("was released", "발매됐어요", "열렸어요") ONLY when a supporting source published after that moment states that it happened. '+
    'NEVER use present or future forms ("열려요", "발매해요", "예정이에요", "will be held", "is scheduled", "opens") for a moment that has already passed. '+
    'Events that are still ahead of the current time stay in the future tense. Do not mix tenses for the same event or for two events on the same day.';
})();
const dateContextRule = 'ABSOLUTE DATES ONLY:""")
patch('Code_프롬프트생성',
      "Published drafts may be read days later.';",
      "Published drafts may be read days later.'+_tenseRule;")

# ---------------------------------------------------------------- 6c. official English titles (found in the TXT field test: "크라임씬" came out as 'Keuraim Ssin')
# The shipped rule allowed an official English title only when the SOURCE printed it. Well-known programs with an official English title
# now use it even when the source gives only the Hangul name; unsure -> Revised Romanization as before. CP4 is not changed.
patch('Code_프롬프트생성',
      "An official English title that appears in the source may be used instead.",
      "An official English title may be used instead when it appears in the source, OR when it is the widely used official English title of an established Korean TV, streaming, film or stage program or work and you are CERTAIN of it (for example the variety series 크라임씬 is 'Crime Scene', never 'Keuraim Ssin'). Official means the title its broadcaster or distributor itself uses; it is never a translation you made up. If you are not certain an official English title exists, use the Revised Romanization. Never romanize a title that has a well-known official English title.")

# ---------------------------------------------------------------- 7. new nodes: intake from the stored Telegram messages (read-only)
X0, Y0 = 1200, 1024
add({'name': 'Schedule_M_Poll', 'type': 'n8n-nodes-base.scheduleTrigger', 'typeVersion': 1.2,
     'position': [X0, Y0], 'parameters': {'rule': {'interval': [{'field': 'seconds', 'secondsInterval': 30}]}}})

CLAIM_SQL = """-- No new table needed. B has already finished with a plain '/name' message and stored it as state='ignored'.
-- M claims it exactly once by changing only that row's error_message (B never reads finished rows again).
WITH cand AS (
  SELECT u.update_id,
         btrim(u.payload->'message'->>'text') AS text,
         (u.payload->'message'->>'message_id') AS message_id,
         (u.payload->'message'->>'date')::bigint AS msg_date
  FROM trendhot_v3.telegram_updates u
  WHERE u.bot_key = 'trendhot_main'
    AND u.update_type = 'message'
    AND u.state = 'ignored'
    AND u.error_message = 'UNSUPPORTED_UPDATE'
    AND u.payload->'message'->'chat'->>'id' = '<ADMIN_CHAT_ID>'
    AND u.payload->'message'->'from'->>'id' = '<ADMIN_CHAT_ID>'
    AND COALESCE(u.payload->'message'->'from'->>'is_bot','false') = 'false'
    AND (u.payload->'message'->>'date')::bigint >= extract(epoch from now())::bigint - 1800
    AND btrim(u.payload->'message'->>'text') ~ '^/[^[:space:]@/]{1,30}(@[A-Za-z0-9_]{3,64})?$'
    AND btrim(u.payload->'message'->>'text') !~* '^/(start|help|stop|cancel|settings|기사|article)(@|$)'
  ORDER BY u.update_id
  LIMIT 1
  FOR UPDATE OF u SKIP LOCKED
), upd AS (
  UPDATE trendhot_v3.telegram_updates u
  SET error_message = 'M_MANUAL_CLAIMED', updated_at = now()
  FROM cand c
  WHERE u.bot_key = 'trendhot_main' AND u.update_id = c.update_id
    AND u.state = 'ignored' AND u.error_message = 'UNSUPPORTED_UPDATE'
  RETURNING u.update_id
)
SELECT c.update_id::text AS update_id, c.text AS text, c.message_id, c.msg_date
FROM upd JOIN cand c ON c.update_id = upd.update_id;"""
add({'name': 'Postgres_M_Claim', 'type': 'n8n-nodes-base.postgres', 'typeVersion': 2.6,
     'position': [X0 + 240, Y0], 'credentials': copy.deepcopy(PG_CRED),
     'parameters': {'operation': 'executeQuery', 'query': CLAIM_SQL, 'options': {'connectionTimeout': 15}}})

PARSE_JS = r"""// Turn the claimed Telegram command (/지디, /GD, /아이브 ...) into a manual request. Fails closed.
const row=$input.first().json||{};
const raw=String(row.text||'').normalize('NFKC').trim();
const m=raw.match(/^\/([^\s@\/]{1,30})(?:@[A-Za-z0-9_]{3,64})?$/);
if(!m) throw new Error('M_COMMAND_INVALID');
const typed=m[1];
const key=s=>String(s).normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]/gu,'');

// Alias table. key(any spelling) -> display name + search terms.
// Terms are matched against article text, so keep them specific (no very short or common words).
// To add a person: copy one block, put every spelling fans type in "aliases".
const PEOPLE=[
  {display:'지드래곤', aliases:['지디','GD','지드래곤','G-DRAGON','G Dragon','GDRAGON'], terms:['지드래곤','G-DRAGON']},
];
let hit=null;
for(const p of PEOPLE){ if(p.aliases.some(a=>key(a)===key(typed))){ hit=p; break; } }
const display=hit?hit.display:typed;
const terms=hit?hit.terms:[typed];
if(key(display).length<2) throw new Error('M_QUERY_TOO_SHORT');
return [{json:{
  mode:'MANUAL_TOPIC',
  manualQuery:display,
  searchTerms:terms,
  aliasHit:Boolean(hit),
  requestText:raw,
  requestUpdateId:String(row.update_id||''),
  requestMessageId:Number(row.message_id||0),
  requestChatId:'<ADMIN_CHAT_ID>',
  requestedAt:new Date().toISOString(),
  e2eAcceptanceMode:false,
  e2eAcceptancePurpose:''
}}];"""
add({'name': 'Code_M_Parse', 'type': 'n8n-nodes-base.code', 'typeVersion': 2,
     'position': [X0 + 720, Y0], 'parameters': {'jsCode': PARSE_JS}})

add({'name': 'Telegram_M_Ack', 'type': 'n8n-nodes-base.telegram', 'typeVersion': 1.2,
     'position': [X0 + 960, Y0], 'onError': 'continueRegularOutput', 'credentials': copy.deepcopy(TG_CRED),
     'parameters': {'chatId': '<ADMIN_CHAT_ID>',
                    'text': "={{ '🔎 「' + $json.manualQuery + '」 기사를 찾는 중입니다.\\n최근 7일 · 지정 4개 매체 · 가장 최근 기사부터 확인합니다.' }}",
                    'additionalFields': {'appendAttribution': False}}})

add({'name': 'Code_M_Context', 'type': 'n8n-nodes-base.code', 'typeVersion': 2,
     'position': [X0 + 1200, Y0],
     'parameters': {'jsCode': "// Telegram_M_Ack replaces the item with the Telegram reply; restore the parsed request.\nreturn [{json:$('Code_M_Parse').first().json}];"}})

link('Schedule_M_Poll', 'Postgres_M_Claim')
link('Postgres_M_Claim', 'Code_M_Parse')
link('Code_M_Parse', 'Telegram_M_Ack')
link('Telegram_M_Ack', 'Code_M_Context')
link('Code_M_Context', 'CP0_EditorialPolicy')

# ---------------------------------------------------------------- 8. new nodes: web search (7 days, 4 outlets) + page verification
SEARCH_BUILD_JS = r"""// Two web-search requests per approved outlet (8 in total). Results are only candidates; every page is re-read and verified next.
//  pass A: articles whose headline / lead is about the person.
//  pass B: articles about the person's group / project / agency that name the person only inside the text (a very common miss).
const ctx=$('CP0_EditorialPolicy').first().json||{};
const terms=(Array.isArray(ctx.searchTerms)&&ctx.searchTerms.length?ctx.searchTerms:[ctx.manualQuery]).map(String).filter(Boolean);
if(!terms.length) throw new Error('M_SEARCH_TERMS_MISSING');
const kstDay=ms=>new Date(ms+9*3600000).toISOString().slice(0,10);
const today=kstDay(Date.now()), from=kstDay(Date.now()-7*86400000);
const HOSTS=['tenasia.co.kr','sports.khan.co.kr','mk.co.kr','nc.press'];
const common='You find recent Korean entertainment news articles. Today is '+today+' (KST); only articles published from '+from+' to '+today+' count. '+
 'Search the web restricted to ONE news site. Return ONE JSON object only, no prose: {"articles":[{"url": string, "title": string, "publishedDate": "YYYY-MM-DD" or null}]}. '+
 'Use the exact article URLs that the search returned; never guess or construct a URL. Order by publication time, NEWEST FIRST: articles from the last 24 hours and from today come before older ones. If you find none, return {"articles":[]}. ';
const PASS={
  A: common+'List up to 8 article pages that are mainly about the requested person or group.',
  B: common+'First work out which group, project, drama or agency the requested person belongs to. Then list up to 8 article pages about that group, project or agency '+
     '(comebacks, albums, schedules, interviews, photos) in which the requested person is named, even if the headline does not name the person.'
};
const out=[];
for(const host of HOSTS) for(const pass of ['A','B']){
  out.push({json:{searchHost:host,searchPass:pass,searchBody:{
    model:'gpt-6-luna',reasoning:{effort:'low'},
    tools:[{type:'web_search',filters:{allowed_domains:[host]}}],
    include:['web_search_call.action.sources'],
    max_output_tokens:2000,
    input:[{role:'system',content:PASS[pass]},
           {role:'user',content:'Site: '+host+'\nPerson or group: '+terms.join(' / ')+'\nPeriod: '+from+' to '+today+' (KST). Search in Korean and in English. Newest articles first.'}]
  }}});
}
return out;"""
add({'name': 'Code_M_BuildSearch', 'type': 'n8n-nodes-base.code', 'typeVersion': 2,
     'position': [4752, 1900], 'parameters': {'jsCode': SEARCH_BUILD_JS}})

add({'name': 'HTTP_M_WebSearch', 'type': 'n8n-nodes-base.httpRequest', 'typeVersion': 4.2,
     'position': [4992, 1900], 'onError': 'continueRegularOutput', 'credentials': copy.deepcopy(OPENAI_CRED),
     'parameters': {
         'method': 'POST', 'url': 'https://api.openai.com/v1/responses',
         'authentication': 'genericCredentialType', 'genericAuthType': 'httpHeaderAuth',
         'sendHeaders': True, 'headerParameters': {'parameters': [{'name': 'Content-Type', 'value': 'application/json'}]},
         'sendBody': True, 'specifyBody': 'json', 'jsonBody': '={{ JSON.stringify($json.searchBody) }}',
         'options': {'timeout': 120000,
                     'batching': {'batch': {'batchSize': 8, 'batchInterval': 0}},
                     'response': {'response': {'neverError': True, 'responseFormat': 'json'}}}}})

VERIFY_JS = r"""// Re-read every URL found by the web search and keep only pages that really are approved-outlet articles
// published within the last 7 days that name the requested person. Never throws: on failure it returns no items.
const ctx=$('CP0_EditorialPolicy').first().json||{};
const terms=(Array.isArray(ctx.searchTerms)&&ctx.searchTerms.length?ctx.searchTerms:[ctx.manualQuery]).map(t=>String(t).normalize('NFKC').trim()).filter(Boolean);
const LOOKBACK_H=Number((ctx.policy||{}).manualFallbackLookbackHours||168);
const ALLOWED=new Set(['tenasia.co.kr','sports.khan.co.kr','mk.co.kr','nc.press']);
const status={requests:0,responsesOk:0,urlsFound:0,urlsAllowed:0,rssDeepQueued:0,pagesFetched:0,verified:0,verifiedViaBody:0,rejected:{},hostNewest:{},hostVerified:{}};
const rej=(why)=>{status.rejected[why]=(status.rejected[why]||0)+1;};

const hostOf=u=>{const m=String(u||'').match(/^https:\/\/([^/?#]+)/i);return String(m?.[1]||'').toLowerCase().replace(/^www\./,'');};
function canon(raw){
  const m=String(raw||'').trim().replace(/&amp;/g,'&').match(/^https:\/\/([^/?#]+)([^?#]*)(?:\?([^#]*))?(?:#.*)?$/i);
  if(!m) return '';
  const h=m[1].toLowerCase().replace(/^www\./,'');
  if(!ALLOWED.has(h)) return '';
  const path=(m[2]||'/').replace(/\/$/,'')||'/';
  if(h==='mk.co.kr'&&!/^\/news\/musics\/\d+$/.test(path)) return '';   // same music-only scope as the RSS gate
  const q=(m[3]||'').split('&').filter(Boolean).filter(p=>!/^(utm_[^=]*|fbclid|gclid|ref)=/i.test(p)).sort().join('&');
  return 'https://'+m[1].toLowerCase()+path+(q?'?'+q:'');
}
const norm=s=>String(s||'').normalize('NFKC').toLowerCase();
function matchOne(textNorm,term){
  const t=norm(term);
  if(/^[a-z0-9][a-z0-9 \-]*$/.test(t)){
    const esc=t.replace(/[.*+?^${}()|[\]\\]/g,'\\$&').replace(/[ \-]+/g,'[\\s\\-]?');
    return new RegExp('(?<![a-z0-9])'+esc+'(?![a-z0-9])').test(textNorm);
  }
  const toks=t.match(/[\p{L}\p{N}]{2,}/gu)||[t];
  return toks.every(x=>textNorm.includes(x));
}
const matchesTerms=t=>terms.some(x=>matchOne(norm(t),x));
const decode=s=>String(s||'').replace(/&amp;/gi,'&').replace(/&quot;/gi,'"').replace(/&#(?:39|x27);|&apos;/gi,"'").replace(/&nbsp;/gi,' ').replace(/&#(\d+);/g,(_,n)=>Number(n)<=0x10ffff?String.fromCodePoint(Number(n)):'');
function metaMap(html){
  const out=[];
  for(const tag of String(html).matchAll(/<meta\b[^>]*>/gi)){
    const attrs={};
    for(const a of tag[0].matchAll(/([A-Za-z][\w:-]*)\s*=\s*(?:"([^"]*)"|'([^']*)')/g)) attrs[a[1].toLowerCase()]=decode(a[2]??a[3]??'');
    out.push(attrs);
  }
  return out;
}
function metaVal(metas,names){
  for(const n of names){
    const hit=metas.find(m=>(m.property===n||m.name===n||m.itemprop===n)&&m.content);
    if(hit) return String(hit.content).trim();
  }
  return '';
}
function jsonLdDate(html){
  for(const b of String(html).matchAll(/<script[^>]*type=["']application\/ld\+json["'][^>]*>([\s\S]*?)<\/script>/gi)){
    try{
      const stack=[JSON.parse(b[1])];
      while(stack.length){
        const x=stack.pop();
        if(Array.isArray(x)){stack.push(...x);continue;}
        if(x&&typeof x==='object'){ if(typeof x.datePublished==='string'&&x.datePublished) return x.datePublished; stack.push(...Object.values(x)); }
      }
    }catch(e){}
  }
  return '';
}
const BODY_MARK={'tenasia.co.kr':/id=["']article-body["']/i,'sports.khan.co.kr':/id=["']articleBody["']/i,'mk.co.kr':/class=["'][^"']*news_cnt_detail_wrap/i,'nc.press':/id=["']article-view-content-div["']/i};
function bodyText(url,html){
  const mk=BODY_MARK[hostOf(url)]; if(!mk) return '';
  const m=mk.exec(html); if(!m) return '';
  const start=html.lastIndexOf('<',m.index); if(start<0) return '';
  const tag=(html.slice(start).match(/^<([a-z0-9]+)/i)||[])[1]; if(!tag) return '';
  // cut at the matching closing tag so sidebar / related-article widgets after the body are never read
  const re=new RegExp('<(/?)'+tag+'\\b[^>]*>','gi'); re.lastIndex=start;
  let depth=0,end=-1,mm;
  while((mm=re.exec(html))){
    if(mm[1]==='/'){ depth--; if(depth===0){ end=mm.index; break; } }
    else if(!/\/>$/.test(mm[0])) depth++;
    if(mm.index-start>150000) break;
  }
  const seg=end>0?html.slice(start,end):html.slice(start,start+1800);
  return decode(seg.replace(/<script[\s\S]*?<\/script>/gi,' ').replace(/<style[\s\S]*?<\/style>/gi,' ').replace(/<[^>]*>/g,' ')).replace(/\s+/g,' ').trim().slice(0,6000);
}
function mentionSentence(text){
  for(const sent of String(text).split(/(?<=[.!?。다요])\s+/)){ if(matchesTerms(sent)) return sent.slice(0,200); }
  return '';
}
function toIso(raw){
  let s=String(raw||'').trim();
  if(!s) return '';
  if(/^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?$/.test(s)) s=s.replace(' ','T')+'+09:00';
  else if(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?$/.test(s)) s=s+'+09:00';
  const t=Date.parse(s);
  return Number.isFinite(t)?new Date(t).toISOString():'';
}

try{
  // 1) collect candidate URLs from citations, the search sources list, and the model's JSON
  const found=new Map();
  const add=u=>{ if(!u) return; status.urlsFound++; const c=canon(u); if(c){ status.urlsAllowed++; const k=c.replace(/^https:\/\/www\./,'https://'); if(!found.has(k)) found.set(k,c); } else rej('URL_NOT_APPROVED_OUTLET_OR_SCOPE'); };
  for(const it of $input.all()){
    const r=it.json||{};
    status.requests++;
    if(r.error||!Array.isArray(r.output)) continue;
    status.responsesOk++;
    for(const o of r.output){
      if(o.type==='web_search_call') for(const s of (o.action?.sources||[])) add(s?.url);
      if(o.type==='message') for(const c of (o.content||[])){
        for(const a of (c.annotations||[])) if(a.type==='url_citation') add(a.url);
        const m=String(c.text||'').match(/\{[\s\S]*\}/);
        if(m){ try{ const v=JSON.parse(m[0]); for(const a of (v.articles||[])) add(a?.url); }catch(e){} }
      }
    }
  }
  const web=[...found.values()].slice(0,24);
  // 1b) Newest approved-outlet RSS items (inside the window) whose title/lead do not name the person: read their body too,
  //     because an article about a group often names a member only in the second paragraph.
  //     Budget is PER OUTLET (10 newest each) so one busy outlet cannot use up the whole budget and hide another outlet's newest article.
  const nowMs=Date.now();
  const seenKey=new Set(web.map(u=>u.replace(/^https:\/\/www\./,'https://')));
  const feed=Array.isArray(($('CP0_MusicFeedGate').first().json||{}).normalizedFeedItems)?$('CP0_MusicFeedGate').first().json.normalizedFeedItems:[];
  const deep=[],perHost={};
  for(const f of [...feed].sort((a,b)=>Date.parse(b.isoDate||b.pubDate||0)-Date.parse(a.isoDate||a.pubDate||0))){
    const t=Date.parse(f.isoDate||f.pubDate||'');
    if(!Number.isFinite(t)||(nowMs-t)/3600000>LOOKBACK_H||nowMs-t<-1800000) continue;
    if(matchesTerms(String(f.title||'')+' '+String(f.contentSnippet||f.content||''))) continue;   // already matches by title/lead
    const c=canon(f.link); if(!c) continue;
    const k=c.replace(/^https:\/\/www\./,'https://'); if(seenKey.has(k)) continue;
    const h=hostOf(c); perHost[h]=(perHost[h]||0)+1; if(perHost[h]>10) continue;
    seenKey.add(k); deep.push(c);
  }
  status.rssDeepQueued=deep.length;
  const urls=[...web,...deep].slice(0,64);

  // 2) fetch and verify each page (same checks as the article pipeline: real page, publish time, outlet host)
  const now=Date.now();
  const items=[];
  const verifyOne=async url=>{
    let res;
    try{
      res=await this.helpers.httpRequest({method:'GET',url,headers:{'User-Agent':'Mozilla/5.0 (compatible; TrendHotArticleVerifier/1.1)','Accept':'text/html,application/xhtml+xml'},
        timeout:15000,returnFullResponse:true,ignoreHttpStatusCodes:true,encoding:'text'});
    }catch(e){ rej('FETCH_FAILED'); return; }
    status.pagesFetched++;
    const code=Number(res.statusCode||res.status||0);
    const html=typeof res.body==='string'?res.body:String(res.body||'');
    if(code!==200||html.length<500){ rej('HTTP_'+code); return; }
    const metas=metaMap(html);
    const title=decode(metaVal(metas,['og:title','twitter:title'])||(html.match(/<title[^>]*>([\s\S]*?)<\/title>/i)||[])[1]||'').replace(/\s+/g,' ').trim();
    const desc=decode(metaVal(metas,['og:description','description','twitter:description'])).replace(/\s+/g,' ').trim();
    const iso=toIso(metaVal(metas,['article:published_time','datePublished','og:regDate'])||jsonLdDate(html));
    if(!title){ rej('NO_TITLE'); return; }
    if(!iso){ rej('NO_PUBLISH_TIME'); return; }
    const ageH=(now-Date.parse(iso))/3600000;
    if(ageH<-0.5||ageH>LOOKBACK_H){ rej(ageH<0?'DATE_IN_FUTURE':'OLDER_THAN_7_DAYS'); return; }
    let via='TITLE_OR_LEAD',lead=desc;
    if(!matchesTerms(title+' '+desc)){
      const body=bodyText(url,html);
      if(!body||!matchesTerms(body)){ rej('PERSON_NOT_IN_TITLE_LEAD_OR_BODY'); return; }
      via='BODY'; status.verifiedViaBody++;
      lead=('[본문] '+mentionSentence(body)+' '+desc).trim();
    }
    status.verified++;
    const hh=hostOf(url); status.hostVerified[hh]=(status.hostVerified[hh]||0)+1;
    if(!status.hostNewest[hh]||Date.parse(iso)>Date.parse(status.hostNewest[hh])) status.hostNewest[hh]=iso;
    items.push({title,link:url,isoDate:iso,pubDate:iso,contentSnippet:lead.slice(0,1500),sourceHost:hostOf(url),discoveryFeed:'WEB_OR_RSS_VERIFIED',termVerified:true,termVia:via});
  };
  for(let i=0;i<urls.length;i+=8) await Promise.all(urls.slice(i,i+8).map(verifyOne));
  items.sort((a,b)=>Date.parse(b.isoDate)-Date.parse(a.isoDate));
  return [{json:{searchItems:items,searchStatus:status}}];
}catch(e){
  status.error=String(e&&e.message||e).slice(0,120);
  return [{json:{searchItems:[],searchStatus:status}}];
}"""
add({'name': 'Code_M_VerifyPages', 'type': 'n8n-nodes-base.code', 'typeVersion': 2,
     'position': [5232, 1900], 'parameters': {'jsCode': VERIFY_JS}})

# rewire: WPRecentPosts -> BuildSearch -> WebSearch -> VerifyPages -> PrepareManualPool
unlink_all('CPM_WPRecentPosts')
link('CPM_WPRecentPosts', 'Code_M_BuildSearch')
link('Code_M_BuildSearch', 'HTTP_M_WebSearch')
link('HTTP_M_WebSearch', 'Code_M_VerifyPages')
link('Code_M_VerifyPages', 'CPM_PrepareManualPool')

# ---------------------------------------------------------------- 9. empty result -> Telegram notice (no error, nothing created)
IF_NODE = copy.deepcopy(N['CP0_ModeRoute'])
IF_NODE['id'] = uid()
IF_NODE['name'] = 'IF_M_PoolFound'
IF_NODE['position'] = [4992, 1760]
IF_NODE['parameters']['conditions']['conditions'][0]['id'] = uid()
IF_NODE['parameters']['conditions']['conditions'][0]['leftValue'] = '={{ $json.noMatch !== true }}'
add(IF_NODE)

NOART_JS = r"""const j=$input.first().json||{};
const s=j.searchStatus||{};
const web=s.error?'웹 검색 오류로 확인하지 못함':(s.responsesOk>0?('웹 검색 '+Number(s.verified||0)+'건 확인'):'웹 검색 응답 없음');
const text='🔎 「'+String(j.manualQuery||'')+'」 기사를 찾지 못했습니다.\n'+
 '범위: 최근 7일 · 텐아시아 / 스포츠경향 / 매일경제 스타투데이 / 뉴스컬처\n'+
 'RSS '+Number(j.feedCount||0)+'건, '+web+' — 쓸 수 있는 기사가 없었습니다.\n'+
 '(WordPress 글은 만들어지지 않았습니다.)';
return [{json:{stopText:text}}];"""
add({'name': 'Code_M_NoArticle', 'type': 'n8n-nodes-base.code', 'typeVersion': 2,
     'position': [5232, 1760], 'parameters': {'jsCode': NOART_JS}})
add({'name': 'Telegram_M_NoArticle', 'type': 'n8n-nodes-base.telegram', 'typeVersion': 1.2,
     'position': [5472, 1760], 'credentials': copy.deepcopy(TG_CRED),
     'parameters': {'chatId': '<ADMIN_CHAT_ID>', 'text': '={{ $json.stopText }}', 'additionalFields': {'appendAttribution': False}}})

unlink_all('CPM_PrepareManualPool')
link('CPM_PrepareManualPool', 'IF_M_PoolFound')
link('IF_M_PoolFound', 'CP7_5_PreClusterBuckets', out=0)
link('IF_M_PoolFound', 'Code_M_NoArticle', out=1)
link('Code_M_NoArticle', 'Telegram_M_NoArticle')

# ---------------------------------------------------------------- 9b. quality-check hold: tell the user and try the next newest article (A ends silently here)
QSTOP_JS = r"""// A quality-check hold (CP4) ends silently in A. In M the user asked for this article, so say why and fall through to the next article.
const g=($('CP4_QualityGate').first().json||{}).qualityGate||{};
const title=String(($('Code_응답파싱').first().json||{}).korTitle||'').slice(0,60);
const label={QUALITY_FAIL:'AI 사실 검증에서 탈락(FAIL)',QUALITY_REVIEW_REQUIRED:'AI 사실 검증이 사람 검토를 요구함(REVIEW)',PASS_WITH_MATERIAL_ISSUES:'통과했지만 중요한 문제가 남아 있음',LOW_CONFIDENCE_PASS:'검증 신뢰도가 낮음',QUALITY_GATE_REJECTED:'품질 검사에서 거절됨'}[g.holdReason]||String(g.holdReason||'품질 검사 보류');
const issues=(Array.isArray(g.materialIssues)?g.materialIssues:[]).slice(0,3).map(i=>'- '+String(i.type||'ISSUE')+(i.draftLanguage?' ('+i.draftLanguage+')':'')+': '+String(i.reason||'').replace(/\s+/g,' ').slice(0,110));
const text='⛔ 이 기사는 품질 검사에서 보류됐습니다.\n제목: '+title+'\n사유: '+label+
 (g.summary?'\n요약: '+String(g.summary).replace(/\s+/g,' ').slice(0,200):'')+
 (issues.length?'\n문제점:\n'+issues.join('\n'):'')+
 '\n(WordPress 글은 만들어지지 않았습니다.)';
return [{json:{stopText:text}}];"""
add({'name': 'Code_M_QualityStop', 'type': 'n8n-nodes-base.code', 'typeVersion': 2,
     'position': [N['CP4_AssertManualHold']['position'][0] + 240, N['CP4_AssertManualHold']['position'][1]],
     'parameters': {'jsCode': QSTOP_JS}})
link('CP4_AssertManualHold', 'Code_M_QualityStop')
link('Code_M_QualityStop', 'CP5_RetryDecision')   # same retry path as photo stops: up to 2 retries, then notify and stop

# ---------------------------------------------------------------- 10. note + metadata
N['CP1_Development_Notice']['parameters']['content'] = (
    "Workflow M — 텔레그램 수동 발급 (/지디, /GD, /이름)\n"
    "A(46)의 글 작성 과정을 복사한 별도 워크플로우. A·B는 수정하지 않음.\n"
    "입력: B가 처리를 끝낸('ignored') 텔레그램 메시지 1건을 한 번만 가져감 (새 DB 표 없음).\n"
    "검색: 4개 지정 매체, 최근 7일, 가장 최근 기사 우선. 웹 검색 결과는 페이지를 다시 읽어 검증.\n"
    "승인 후 발행은 B가 그대로 처리.")
N['CP1_Development_Notice']['position'] = [X0, Y0 - 420]

wf['name'] = 'TrendHot_M_MANUAL_2026-10-29i'
wf['active'] = False
wf.pop('id', None)
wf['versionId'] = uid()
wf['pinData'] = {}
wf['settings'] = {'executionOrder': 'v1', 'binaryMode': 'separate', 'timezone': 'Asia/Seoul'}

json.dump(wf, open(OUT, 'w'), ensure_ascii=False, indent=2)
print('nodes', len(wf['nodes']), '->', OUT)
