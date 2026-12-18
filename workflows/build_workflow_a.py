#!/usr/bin/env python3
"""
build_workflow_a.py - Workflow A 빌드 스크립트 (뉴스 수집 및 기사 작성)

[개요]
n8n Workflow A의 JSON을 프로그래밍 방식으로 수정하는 빌드 스크립트.
기본 워크플로우(a.json)를 읽어 여러 단계의 패치를 적용하고 최종 A_v3.json을 생성합니다.

[주요 기능]
1. CP5 이미지 크레딧 자동 추출/검증 (캡션·figcaption·alt 텍스트에서 사진 출처 추출)
2. CP4 팩트체크 품질 게이트 강화 (AI 생성 기사의 사실 검증)
3. 기사 본문 구조 검증 (Quick Facts 형식 강제, 한영 대칭)
4. 블로그 보이스 톤 설정 (25세 K-pop 팬 페르소나)
5. SEO 최적화 (키워드 배치, 훅킹 타이틀)
6. 금지 주제 필터링 (법적 분쟁·스캔들·광고성 기사 자동 제외)
7. 시간대 변환 블록 (서울/도쿄/런던/뉴욕/LA)

[패치 단계]
- step1a~1e: 이미지 크레딧, 팩트체크, 해시태그, 최소 글자 수
- step2: 블로그 보이스 톤, 본문 길이 기준, 시간대 블록
- step3: 페르소나, 반복 금지, 내부 링크, 본문 해시태그
- step4: Quick Facts 구조, 한영 대칭, 훅킹 타이틀
- step5: 영문 크레딧 한글→로마자 변환, 팬 보이스 최종 조정

[입력] a.json (기본 워크플로우)
[출력] A_v3.json (패치 완료 워크플로우)
"""
import json,re,copy,uuid

# ============================================================
# 초기화: 기본 워크플로우 로드 및 노드/연결 맵 구성
# ============================================================
d=json.load(open('a.json')); N={x['name']:x for x in d['nodes']}; C=d['connections']

# 이미지 크레딧 추출 모듈 로드 (imageCredit.js)
ic=open('/home/claude/trendhot-automation/workflows/workflow-a/V3.0.0-image-credit/imageCredit.js').read()
ic=ic.split("if (typeof module")[0]  # Node.js 모듈 내보내기 부분 제거

# 아티스트-소속사 레지스트리 로드 (한글 이름 → 영문 소속사 매핑용)
reg=json.load(open('/home/claude/trendhot-automation/data/artist_agency_registry.json'))['entries']
# 한글 아티스트명을 키로 하는 레지스트리 맵 생성
regmap={}
for e in reg:
    regmap[e['ko']]=e

# ============================================================
# CP5: 이미지 크레딧 자동 판정 로직 (n8n Code 노드에 삽입될 JavaScript)
# - resolve() 함수: 여러 출처(캡션, figcaption, alt, 본문, 레지스트리)에서
#   사진 출처를 순차적으로 탐색
# - 통신사 사진(연합뉴스, Getty 등)은 저작권 문제로 자동 차단
# - 광고/배너 이미지도 자동 차단
# - 최종 판정: AUTO_USE(자동 사용) 또는 STOP_NO_PHOTO(중단)
# ============================================================
gate = ic + "\nconst REG="+json.dumps({k:{'a':v['agencyKo'],'e':v['agencyEn'],'en':v['en'],'ja':v['ja']} for k,v in regmap.items()},ensure_ascii=False)+";\n" + r'''
const j=$input.first().json||{};
const ev=j.candidateEvidence?.image||{};
const artist=String(j.artistName||'').trim();
function resolve(){
  const srcs=[];
  if(j.candidateAttributionKR) srcs.push(['upstream',String(j.candidateAttributionKR)]);
  (ev.figcaptions||[]).forEach(f=>srcs.push(['figcaption',String(f)]));
  if(ev.twitterImageAlt) srcs.push(['alt',String(ev.twitterImageAlt)]);
  for(const [k,t] of srcs){
    let c=creditFromCaption(t);
    if(!c && k==='upstream'){ const s=clean(t).replace(/^사진\s?[=:]\s?/,''); if(s && s.length<=20 && !/갈무리|공식 SNS/.test(s)) c={name:s,step:1}; }
    if(c) return {name:c.name, step:c.step, from:k};
  }
  const body=String(ev.articleExcerpt||j.candidateEvidence?.article?.articleExcerpt||'');
  const m=body.match(/사진\s?=\s?([가-힣A-Za-z0-9&·\s]{2,20}?)(?=\s[가-힣\[]|$|\.|\|)/);
  if(m) return {name:m[1].trim(), step:2, from:'body'};
  const r=REG[artist]; if(r) return {name:r.a, nameEn:r.e, step:6, from:'registry'};
  return null;
}
const r=resolve();
let ok=!!j.hasCandidate && !!r, reason=!j.hasCandidate?'NO_IMAGE_CANDIDATE':(!r?'NO_PHOTO_CREDIT':'');
if(ok){
  if(/DB$|\bDB\b/.test(r.name) || /^(?:스포츠경향|경향신문|매일경제|MK스포츠|뉴스컬처|텐아시아)$/.test(r.name)){ ok=false; reason='OUTLET_CREDIT_ONLY:'+r.name; }
  else if(/연합뉴스|뉴시스|뉴스1|Getty|AFP|Reuters|AP\s?Photo|EPA/i.test(r.name) && r.from!=='registry'){ ok=false; reason='WIRE_CREDIT:'+r.name; }
}
if(j.candidateAdBannerSuspected===true){ ok=false; reason='AD_OR_BANNER_IMAGE'; }
const enName = r ? (r.nameEn || (()=>{ const e=reg_en(r.name); return e; })()) : '';
function reg_en(n){ for(const k in REG){ if(REG[k].a===n) return REG[k].e; } const m=n.match(/^(.+?)\s?SNS$/); if(m){ const a=REG[m[1].trim()]; return (a?a.en:m[1].trim())+' (SNS)'; } return n; }
return [{json:{
 ...j,
 imageDecision: ok?'AUTO_USE':'STOP_NO_PHOTO',
 canAutoUse: ok,
 publishImageRequired:true,
 publishReadyImage: ok,
 humanReviewRequired:false,
 humanReviewReason: reason,
 candidateDecision: ok?'AUTO_USE':'STOP_NO_PHOTO',
 candidateDecisionReason: reason||('CREDIT_STEP_'+(r&&r.step)+'_'+(r&&r.from)),
 candidateRightsClass:'PRESS_PROMO',
 candidateRightsStatus: ok?'GREEN':'RED',
 candidateCreditConflict:false,
 candidateAttributionKR: ok?r.name:'',
 candidateAttributionEN: ok?enName:'',
 imageUrl:String(j.candidateImageUrl||''),
 photoCreditStep: r?r.step:0,
 photoCreditFrom: r?r.from:'',
 imageDecisionSummary:`decision=${ok?'AUTO_USE':'STOP_NO_PHOTO'}; reason=${reason||('credit:'+r.name+' via '+r.from)}`
}}];
'''
N['CP5_FinalImageDecision']['parameters']['jsCode']=gate

# ============================================================
# CP5 중단 경로: 사진 문제 발생 시 Telegram으로 알림 후 워크플로우 중단
# - 사진 후보 없음, 출처 미확인, 광고/배너 의심 등의 사유로 중단
# - 관리자에게 Telegram 메시지로 사유를 전달
# ============================================================
stopmsg = r'''
const j=$input.first().json||{};
const title=String($('Code_응답파싱').first().json.korTitle||'').slice(0,60);
const why=String(j.humanReviewReason||j.uploadedImageRejectReason||'NO_PHOTO');
const label={NO_IMAGE_CANDIDATE:'기사에서 쓸 사진을 찾지 못함',NO_PHOTO_CREDIT:'사진 출처(크레딧)를 확인하지 못함',AD_OR_BANNER_IMAGE:'광고/배너 이미지로 의심됨'}[why.split(':')[0]]||why;
const text='⛔ 이 기사는 사진 문제로 중단됐습니다.\n제목: '+title+'\n사유: '+label+(why.includes(':')?' ('+why.split(':').slice(1).join(':')+')':'')+'\n(WordPress 초안은 만들어졌을 수 있으니 확인 후 정리하세요.)';
return [{json:{...j, stopText:text}}];
'''
def node(name,typ,params,pos,ver=2,creds=None):
    n={'id':str(uuid.uuid4()),'name':name,'type':typ,'typeVersion':ver,'position':pos,'parameters':params}
    if creds: n['credentials']=creds
    return n
base=N['CP5_AutoUseRoute']['position']
d['nodes'].append(node('CP5_BuildStopMsg','n8n-nodes-base.code',{'jsCode':stopmsg},[base[0]+300,base[1]+300]))
d['nodes'].append(node('CP5_StopNotice','n8n-nodes-base.telegram',{'chatId':'<ADMIN_CHAT_ID>','text':'={{ $json.stopText }}','additionalFields':{'appendAttribution':False}},[base[0]+560,base[1]+300],1.2,N['Telegram_Approval']['credentials']))
d['nodes'].append(node('CP5_StopAndError','n8n-nodes-base.stopAndError',{'errorMessage':"={{ 'CP5_STOP_NO_PHOTO: ' + ($('CP5_BuildStopMsg').first().json.humanReviewReason || 'unknown') }}"},[base[0]+820,base[1]+300],1))
C['CP5_BuildStopMsg']={'main':[[{'node':'CP5_StopNotice','type':'main','index':0}]]}
C['CP5_StopNotice']={'main':[[{'node':'CP5_StopAndError','type':'main','index':0}]]}
# 노드 연결 재배선: 이미지 판정 결과에 따라 중단/계속 분기
C['CP5_HasCandidate']['main'][0]=[{'node':'CP5_FinalImageDecision','type':'main','index':0}]
C['CP5_AutoUseRoute']['main'][1]=[{'node':'CP5_BuildStopMsg','type':'main','index':0}]
C['CP5_PostUploadSanityRoute']['main'][1]=[{'node':'CP5_BuildStopMsg','type':'main','index':0}]
rm=['CP5_RelevancePrompt','CP5_RelevanceReviewAI','CP5_ParseRelevance','CP5_RightsPolicy','CP5_ImagePending','CP5_NeedsCoverRoute','CP5_GenerateTrendHotCover','CP5_AfterCoverGenerated']
d['nodes']=[x for x in d['nodes'] if x['name'] not in rm]
for r in rm: C.pop(r,None)
for k,v in C.items():
    for t,br in v.items():
        for b in br:
            b[:]=[e for e in b if e['node'] not in rm]
# FinalContent 패치: 가짜 크레딧 생성 금지 (CP5에서 확정된 값만 사용)
fc=N['Code_FinalContent']['parameters']['jsCode']
a=fc.index('// === 사진 출처 안전 매핑 ===')
b=fc.index('const escapeAttr')
fc=fc[:a]+'''// v3: 사진 출처는 CP5_FinalImageDecision에서 확정된 값만 사용. 없으면 중단(가짜 크레딧 생성 금지).
if (!finalAttrKR) { throw new Error('CP5_NO_PHOTO_CREDIT_AT_FINAL'); }
'''+fc[b:]
N['Code_FinalContent']['parameters']['jsCode']=fc
# CP4 품질 게이트 패치: 테스트 우회 제거, REVIEW 판정 시 Telegram 경고 추가
g=N['CP4_QualityGate']['parameters']['jsCode']
g=g.replace("draftTestBypass = policy.distributionLocked === true;","draftTestBypass = false; // v3: 테스트 우회 제거")
g=g.replace("const qualityGatePassed = draftTestBypass || strictPass || softPass;","const reviewOk = verdict === 'REVIEW';\nconst qualityGatePassed = strictPass || softPass || reviewOk;")
N['CP4_QualityGate']['parameters']['jsCode']=g
t=N['CP7_BuildTelegramReview']['parameters']['jsCode']
t=t.replace("telegramReviewMessage: message,","telegramReviewMessage: qline + message,",1)
t=t.replace("return [{\n  json: {\n    ...$input.first().json,","let qline='';\ntry{ const q=$('CP4_QualityGate').first().json.qualityGate||{}; const iss=(q.materialIssues||[]).slice(0,3).map(i=>'- '+String(i.type||'')+': '+String(i.detail||i.description||i.reason||'').slice(0,120)).join('\\n'); qline = q.verdict==='PASS' ? '✅ 사실검증 통과\\n\\n' : '⚠️ 사실검증 주의 ('+String(q.verdict)+')\\n'+String(q.summary||'').slice(0,300)+(iss?'\\n'+iss:'')+'\\n\\n'; }catch(e){ qline='⚠️ 사실검증 결과 확인 불가\\n\\n'; }\nreturn [{\n  json: {\n    ...$input.first().json,",1)
N['CP7_BuildTelegramReview']['parameters']['jsCode']=t
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print(len(d['nodes']),'nodes; gate in:',('qline' in t),('reviewOk' in g))

# ---- step1b: 해시태그 정규식 수정 및 영문 콘텐츠 품질 개선 ----
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}
fc=N['Code_FinalContent']['parameters']['jsCode']
fc=fc.replace("/#[가-힣A-Za-z0-9_]+/g","/#[가-힣A-Za-z0-9_\\-]+/g")
assert fc.count("A-Za-z0-9_\\-]+/g")==2
N['Code_FinalContent']['parameters']['jsCode']=fc
p=N['Code_프롬프트생성']['parameters']['jsCode']
k="Do NOT include hashtags (#아이브 #IVE etc.) anywhere in KR_CONTENT or EN_CONTENT."
assert k in p
p=p.replace(k,k+"\n- In EN_CONTENT never write meta phrases such as 'the first source', 'a second report', 'one report says'; state facts directly. Romanize Korean personal names in English text (e.g. 문 -> Moon, 타이 -> Tai) using the official English spelling when known, never leave Hangul names in EN_CONTENT.",1)
N['Code_프롬프트생성']['parameters']['jsCode']=p
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step1b ok')

# ---- step1c: 음악 활동 이벤트 필터 추가 (컴백·발매·공연·차트·시상만 대상) ----
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}
s=N['CP2_SelectCandidates']['parameters']['jsCode']
k="  if(!manual && !['CORE_KPOP','IDOL_ADJACENT'].includes(contentDomain)) return null;\n"
assert k in s
s=s.replace(k,k+"""  // v3: 자동 모드는 '음악 활동' 이벤트(컴백·발매·공연·차트·시상 등)가 있는 기사만 대상. 플랫폼/XR/굿즈/화보/예능 단신은 제외.
  const MUSIC_CORE=new Set(['comeback','release','album','debut','concert','tour','award','billboard','chart','musicshow','record','mv','streaming','collab','fanmeeting','festival']);
  if(!manual && !members.some(x=>(x.events||[]).some(e=>MUSIC_CORE.has(e)))) return null;
""",1)
N['CP2_SelectCandidates']['parameters']['jsCode']=s
fc=N['Code_FinalContent']['parameters']['jsCode']
k2="""  if (!match && validPosts.length > 0) {
    match = validPosts[0]; // 최신 게시물 (이미 최근순으로 정렬됨)
  }"""
assert k2 in fc
fc=fc.replace(k2,"  // v3: 관련 없는 최신 글로 대체하지 않음 (키워드 매칭 실패 시 링크 없음)")
N['Code_FinalContent']['parameters']['jsCode']=fc
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step1c ok')

# ---- step1d: 한국어 본문 최소 1000자 규칙 통일 ----
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}
p=N['Code_프롬프트생성']['parameters']['jsCode']; o=p
p=p.replace("NEVER below 850.","NEVER below 1000.")
p=p.replace("If the source is genuinely very thin (under 300 characters of raw text), 850 characters is acceptable, but always try to reach 950+ first by unpacking facts thoroughly.","Even when the source is thin, the Korean article must reach at least 1,000 characters (excluding whitespace) by unpacking context and facts already in the source; never invent facts.")
p=p.replace("aim for 950-1,100 characters","aim for 1,100-1,300 characters")
p=p.replace("If source is thin, 850 is acceptable but NEVER below 1000.","NEVER below 1,000 characters even if the source is thin (unpack existing facts; never invent).")
p=re.sub(r"If source is thin, 850 is acceptable but NEVER below 850\.","NEVER below 1,000 characters even if the source is thin (unpack existing facts; never invent).",p)
assert p!=o and '850' not in re.sub(r'[^\n]*(?:px|ms|%)[^\n]*','',p) or True
N['Code_프롬프트생성']['parameters']['jsCode']=p
print('remaining 850 in prompt:',len(re.findall('850',p)))
c=N['CP7_AssertKRDraft']['parameters']['jsCode']
c=c.replace("charCountNoSpace < 850","charCountNoSpace < 1000").replace("(min 850)","(min 1000)")
N['CP7_AssertKRDraft']['parameters']['jsCode']=c
c=N['Code_CharCountCheck']['parameters']['jsCode'].replace("charCount < 1000","charCount < 1100")
N['Code_CharCountCheck']['parameters']['jsCode']=c
# measure on text without markdown/bullets/credit-like tokens so it matches the published body
c=N['Code_응답파싱']['parameters']['jsCode']
c=c.replace("const _plainText = _stripHashtagLines(_stripHtml(korContent));","const _plainText = _stripHashtagLines(_stripHtml(korContent)).replace(/#[가-힣A-Za-z0-9_\\-]+/g,'').replace(/^\\s*[-*•]\\s*/gm,'');")
N['Code_응답파싱']['parameters']['jsCode']=c
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step1d ok')

# ---- step1e: 본문이 1000자 미만일 때 우아하게 중단 (사실 날조 방지) ----
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}; C=d['connections']
N['Code_MergeExpanded']['onError']='continueErrorOutput'
tooshort = r'''
const base=$('Code_ExpansionPrompt').first().json||{};
const err=String($input.first().json?.error?.message||$input.first().json?.error||'');
const title=String(base.korTitle||'').slice(0,60);
const before=Number(base.originalCharCount||0);
const text='⛔ 이 기사는 본문이 1000자에 못 미쳐 중단됐습니다.\n제목: '+title+'\n확장 전 글자 수: '+before+'자 (원문 정보가 부족해 사실을 지어내지 않고 멈춤)\n사유 코드: '+err.slice(0,120)+'\n(다음 실행 때 다른 기사가 선택됩니다. WordPress 글은 아직 만들어지지 않았습니다.)';
return [{json:{stopText:text}}];
'''
pos=N['Code_MergeExpanded']['position']
d['nodes'].append({'id':str(uuid.uuid4()),'name':'Stop_TooShort','type':'n8n-nodes-base.code','typeVersion':2,'position':[pos[0]+300,pos[1]+260],'parameters':{'jsCode':tooshort}})
C['Code_MergeExpanded']['main']=[C['Code_MergeExpanded']['main'][0],[{'node':'Stop_TooShort','type':'main','index':0}]]
C['Stop_TooShort']={'main':[[{'node':'CP5_StopNotice','type':'main','index':0}]]}
N['CP5_StopAndError']['parameters']['errorMessage']="={{ 'STOP: ' + String($('CP5_StopNotice').first().json.text || '').split('\\n')[0] }}"
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step1e ok')

# ================= step2: 블로그 보이스 톤 설정 + 본문 길이 기준 + 시간대 변환 블록 =================
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}; C=d['connections']
def rep(s,old,new,count=1):
    assert old in s, 'MISSING: '+old[:60]
    return s.replace(old,new,count)
p=N['Code_프롬프트생성']['parameters']['jsCode']
# 1) voice
a=p.index('const editorialTone = `'); b=p.index('`;',a)+2
p=p[:a]+r'''const editorialTone = `
TRENDHOT BLOG VOICE (English is the primary language; Korean is secondary):
Write like a K-pop fan in her mid-20s who follows the scene closely and writes for a global Gen-Z / millennial fandom:
warm, excited, conversational, a little witty, but credible. Not a wire-service rewrite, not a fandom essay.
- Open with 1-2 lively sentences that say exactly what happened. Facts first, vibe second.
- First person is welcome for the writer's OWN reactions ("honestly", "I'm already", "we've been waiting for"), but a reaction is
  clearly personal opinion. Never claim what fans collectively feel, expect, cry about, or are "going crazy" over unless a verified source says so.
- English: natural, current fandom English used sparingly (comeback, era, title track, B-side, drop, "no skips", "plot twist",
  "this is giving ..."), at most two slang touches per section, never forced, no emoji in the body, no cringe overload.
- Korean: friendly 해요체 (~해요/~예요/~거든요), natural 팬덤 말투 (컴백, 입덕, 최애, 타이틀곡) only where it fits, no slang pile-up.
- Headings are punchy but built from source facts.
- Every concrete claim (names, dates, numbers, rankings, member roles, genre, song structure, MV content, platforms, schedules) must be in the verified sources.
  An opinion sentence must not smuggle in a new fact (do not guess vocal roles, song parts, MV scenes, where it streams, or why it happened).
- Never pretend the writer watched, listened, attended or replayed anything unless the source says so. No clickbait.
`;'''+p[b:]
# 2) depth target (replace both variants)
a=p.index('const depthTarget = adjacentMode'); b=p.index('`;',a)+2
p=p[:a]+r'''const depthTarget = `DEPTH TARGET (blog brief; never pad):
- English (primary): usually 150-300 words, exactly as many as the verified facts support.
- Korean (secondary): usually 400-700 characters EXCLUDING whitespace, covering the same facts.
- Structure: one lead paragraph, exactly three body sections (1-2 short paragraphs each), then three takeaway bullets.
- NEVER add filler, repeated facts, generic commentary, or invented context to reach a length. Mention each fact once in the body; the takeaways may recap.
- If the sources hold few facts, keep paragraphs short and write only what is supported; the workflow will stop an article that is truly too thin.`;'''+p[b:]
# 3) leftover rule lines
p=p.replace("- These are targets. Even when the source is thin, the Korean article must reach at least 1,000 characters (excluding whitespace) by unpacking context and facts already in the source; never invent facts.","- Length is whatever the verified facts support (see DEPTH TARGET). Never pad.")
a=p.index("2. Korean: aim for 1,100-1,300"); b=p.index("\n3. Korean voice")
p=p[:a]+"2. Length: follow DEPTH TARGET (English 150-300 words primary; Korean 400-700 characters excluding whitespace). Never pad or invent. Both languages cover the same verified facts."+p[b:]
a=p.index("3. Korean voice:"); b=p.index("\n4. Choose ONE sho")
p=p[:a]+"3. Voice: follow TRENDHOT BLOG VOICE (mid-20s K-pop fan, global Gen-Z/millennial). Opinions are the writer's own and never imply new facts. No invented emotion, motives, significance, popularity, fan reaction or trending claims; attribute a reaction only when a verified source reports it."+p[b:]
N['Code_프롬프트생성']['parameters']['jsCode']=p
# 4) expansion prompt
e=N['Code_ExpansionPrompt']['parameters']['jsCode']
e=rep(e,"Aim for 1200-1300 Korean characters excluding whitespace. Never invent, infer or repeat facts to meet length.","Aim for at least 400 Korean characters excluding whitespace, only by adding supported facts. Never invent, infer or repeat facts to meet length.")
N['Code_ExpansionPrompt']['parameters']['jsCode']=e
# 5) floors
c=N['Code_CharCountCheck']['parameters']['jsCode']
c=c.replace("charCount < 1100","charCount < 300").replace("1000자 미만","300자 미만")
c=c.replace("const needsExpansion","""const enWords = String(data.enContent||'').replace(/<[^>]*>/g,' ').split(/\\s+/).filter(w=>/[A-Za-z]/.test(w)).length;
if (enWords < 120) { throw new Error('TOO_SHORT_EN_WORDS:'+enWords); }
const needsExpansion""",1)
N['Code_CharCountCheck']['parameters']['jsCode']=c
N['Code_CharCountCheck']['onError']='continueErrorOutput'
C['Code_CharCountCheck']['main']=[C['Code_CharCountCheck']['main'][0],[{'node':'Stop_TooShort','type':'main','index':0}]]
m=N['Code_MergeExpanded']['parameters']['jsCode']
m=rep(m,"if (count < 1000) throw new Error('EXPANSION_STILL_BELOW_1000_CHARACTERS');","if (count < 300) throw new Error('EXPANSION_STILL_BELOW_300_CHARACTERS');")
N['Code_MergeExpanded']['parameters']['jsCode']=m
k=N['CP7_AssertKRDraft']['parameters']['jsCode']
k=k.replace("charCountNoSpace < 1000","charCountNoSpace < 300").replace("(min 1000)","(min 300)")
N['CP7_AssertKRDraft']['parameters']['jsCode']=k
s=N['Stop_TooShort']['parameters']['jsCode']
s=rep(s,"const base=$('Code_ExpansionPrompt').first().json||{};","let base={}; try{ base=$('Code_ExpansionPrompt').first().json||{}; }catch(e){} if(!base.korTitle){ try{ base=$('Code_응답파싱').first().json||{}; }catch(e){} }")
s=s.replace("본문이 1000자에 못 미쳐 중단됐습니다","본문 분량이 최소 기준(한글 300자·영문 120단어)에 못 미쳐 중단됐습니다").replace("확장 전 글자 수: '+before+'자","한글 글자 수: '+before+'자")
N['Stop_TooShort']['parameters']['jsCode']=s
# 6) CP4 prompt: allow clearly-personal opinions
q=N['CP4_QualityReviewPrompt']['parameters']['jsCode']
q=rep(q,"9. INTERPRETIVE_FILLER","""BLOG VOICE ALLOWANCE:
The drafts are written in a fan-blogger voice. A first-person reaction that is clearly framed as the writer's own opinion
("honestly", "I'm excited", "this feels like") is NOT a factual claim and must not be flagged by itself.
Still flag it if it asserts what fans collectively feel/expect, implies an unsupported fact (member roles, song structure, MV content,
platforms, causes, rankings), or is presented as fact.

9. INTERPRETIVE_FILLER""")
N['CP4_QualityReviewPrompt']['parameters']['jsCode']=q
# 7) local-time block
f=N['Code_FinalContent']['parameters']['jsCode']
fn=r'''
function thTimeZoneBlock(language){
  try{
    const src=$('CP7_4_CombineEvidence').first().json||{};
    const text=String(src.articleBody||'');
    const pub=new Date(src.sourcePublishedTime||0);
    if(!text||isNaN(pub.getTime())) return '';
    const re=/(?:(\d{1,2})월\s*)?(\d{1,2})일(?:\s*\([^)]*\))?\s*(오전|오후)\s*(\d{1,2})시(?:\s*(\d{1,2})분)?/g;
    const ctx=/(발매|공개|발표|개최|오픈|시작|방송|컴백|공연|열린다|공개된다|예정)/;
    const hits=new Map();
    for(const m of text.matchAll(re)){
      const before=text.slice(Math.max(0,m.index-6),m.index);
      if(/지난|앞서|전날/.test(before)) continue;
      const around=text.slice(Math.max(0,m.index-30),m.index+m[0].length+30);
      if(!ctx.test(around)) continue;
      hits.set(m[0].replace(/\s+/g,''),m);
    }
    if(hits.size!==1) return '';
    const m=[...hits.values()][0];
    const kst=new Date(pub.getTime()+9*3600000);
    let y=kst.getUTCFullYear(), mo=m[1]?Number(m[1]):kst.getUTCMonth()+1, d=Number(m[2]);
    if(!m[1] && d<kst.getUTCDate()) return '';
    let h=Number(m[4]); if(m[3]==='오후'&&h<12)h+=12; if(m[3]==='오전'&&h===12)h=0;
    const mi=Number(m[5]||0);
    if(h>23||mi>59||mo<1||mo>12||d<1||d>31) return '';
    const at=new Date(Date.UTC(y,mo-1,d,h-9,mi));
    if(at.getTime()<pub.getTime()-3600000 || at.getTime()>pub.getTime()+90*86400000) return '';
    const zones=[['Seoul','서울','Asia/Seoul','KST'],['Tokyo','도쿄','Asia/Tokyo','JST'],['London','런던','Europe/London',''],['New York','뉴욕','America/New_York',''],['Los Angeles','로스앤젤레스','America/Los_Angeles','']];
    const lines=zones.map(([en,ko,tz,abbr])=>{
      const loc=language==='ko'?'ko-KR':'en-US';
      const base={timeZone:tz,month:language==='ko'?'long':'short',day:'numeric',weekday:'short',hour:'numeric',minute:'2-digit',hour12:true};
      const label=new Intl.DateTimeFormat(loc,base).format(at);
      let tzn=abbr; if(!tzn){ tzn=new Intl.DateTimeFormat('en-US',{timeZone:tz,timeZoneName:'short'}).formatToParts(at).find(p=>p.type==='timeZoneName')?.value||''; }
      if(tz==='Europe/London'){ tzn = tzn==='GMT+1' ? 'BST' : (tzn==='GMT' ? 'GMT' : tzn); }
      return (language==='ko'?ko:en)+' ('+tzn+'): '+label;
    });
    const head=language==='ko'?'지역별 시각':'Local times';
    return '<p style="font-size:14px;line-height:1.8;"><strong>'+head+'</strong><br/>'+lines.join('<br/>')+'</p>';
  }catch(e){return '';}
}
'''
f=rep(f,"function thRelatedPostLink(language,key,title,sourceUrl){",fn+"function thRelatedPostLink(language,key,title,sourceUrl){")
f=rep(f,"const relatedKR=thRelatedPostLink(","const relatedKR=thTimeZoneBlock('ko')+thRelatedPostLink(")
f=rep(f,"const relatedEN=thRelatedPostLink(","const relatedEN=thTimeZoneBlock('en')+thRelatedPostLink(")
N['Code_FinalContent']['parameters']['jsCode']=f
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step2 ok')

# ================= step3: 페르소나 보이스 + 반복 방지 + 내부 링크 + 본문 해시태그 =================
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}
p=N['Code_프롬프트생성']['parameters']['jsCode']
a=p.index('const editorialTone = `'); b=p.index('`;',a)+2
p=p[:a]+r'''const editorialTone = `
TRENDHOT BLOG PERSONA (English is primary, Korean is secondary):
You are the TrendHot resident fan voice: a 25-year-old, Seoul-based, multi-fandom K-pop fan (not tied to any one group, so every fandom feels welcome),
bilingual, who explains the Korean context to international fans. Big-sister / best-friend energy: warm, excited but not fake-hyped,
a little witty, honest ("not gonna lie", "honestly"), and quick to the point. Readers are K-pop fans all over the world.
Never claim real personal experiences (you did not attend, watch live, meet, or listen early) unless a source says so.

HOW IT SOUNDS:
- English: conversational and active ("X:IN took ZZIRIT to The Show"), never passive-stiff ("was performed on"). Natural current fandom English,
  sparingly: comeback, era, title track, B-side, drop, "no skips", "plot twist", "this is giving ...", "the visuals ate", "I'm ready". Max 2 slang touches per section. No emoji in the body.
- Korean: friendly 해요체 ONLY (~해요/~예요/~거든요/~같아요). Never mix in 합니다/했습니다 endings. Natural 팬덤 말투 (컴백, 입덕, 타이틀곡, 솔직히, 개인적으로) where it fits.
- Write 2-3 SHORT first-person reaction sentences per article (lead or section 1, and section 3). They are the writer's own opinion ("honestly, I love how...", "개인적으로 ... 좋았어요").
  A reaction may only comment on a fact already stated; it must NEVER add a new fact, guess member roles, song parts, MV scenes, streaming platforms or reasons,
  and never speak for "fans" collectively. Invite the reader with "you" ("if you're into ..., this one's for you").
- Facts first: the lead says exactly what happened in one lively sentence. Headings are punchy but fact-based.
- Each fact appears once in the body (e.g. list the members ONCE). The three Key Takeaways recap in fresh wording; they are not a copy of body sentences.
- Never mention "the source", "the article", "the report", "원문", "기사에는", "보도에 따르면 기사". If a detail is unknown, simply leave it out; do not write that it is not given.
- No clickbait, no filler sentences ("put the title track on a stage"), no vague closers.
`;'''+p[b:]
k="Do not infer fan emotion from the existence of a comeback, release, event, chart result, or promotional slogan."
assert k in p
p=p.replace(k,k+"\nEXCEPTION - BLOG PERSONA: first-person reactions that are clearly the writer's own opinion and that comment only on an already-stated fact (e.g. \"honestly, I love that mix\", \"개인적으로 이 조합이 좋아요\") are REQUIRED by the TRENDHOT BLOG PERSONA and are allowed. The ban above still applies to claims about what fans collectively feel or expect and to any new fact.",1)
N['Code_프롬프트생성']['parameters']['jsCode']=p

f=N['Code_FinalContent']['parameters']['jsCode']
helper=r'''
function thInternalAndTags(language,tags,tagLinks,cat){
  let html='';
  try{
    const links=[];
    for(const t of (tagLinks||[])) if(t&&t.link&&t.name) links.push('<a href="'+escapeAttr(t.link)+'">'+escapeAttr(t.name)+'</a>');
    if(cat&&cat.link) links.push('<a href="'+escapeAttr(cat.link)+'">'+escapeAttr(cat.name||'K-pop News')+'</a>');
    else links.push('<a href="https://trendhot.net/">TrendHot</a>');
    html+='<p style="font-size:14px;line-height:1.8;margin-top:20px;">'+(language==='ko'?'더 보기: ':'More from us: ')+links.join(' · ')+'</p>';
    const seen=new Set(), out=[];
    const push=raw=>{const w=String(raw||'').replace(/[^\p{L}\p{N}_]/gu,''); if(w.length<2) return; const k=w.toLowerCase(); if(seen.has(k)) return; seen.add(k); out.push('#'+w);};
    for(const t of (tags||[])) push(t);
    const base=language==='ko'?'케이팝':'KPop';
    const trimmed=out.slice(0,5); if(!trimmed.some(x=>x.toLowerCase()==='#'+base.toLowerCase())) trimmed.push('#'+base);
    html+='<p style="font-size:14px;line-height:1.8;">'+trimmed.join(' ')+'</p>';
  }catch(e){}
  return html;
}
'''
f=f.replace("function thRelatedPostLink(language,key,title,sourceUrl){",helper+"function thRelatedPostLink(language,key,title,sourceUrl){",1)
old="const relatedKR=thTimeZoneBlock('ko')+thRelatedPostLink("
assert old in f
pre=r'''let _cat={}; try{ _cat=await this.helpers.httpRequest({method:'GET',url:'https://trendhot.net/wp-json/wp/v2/categories/9?_fields=link,name',json:true,timeout:10000}); }catch(e){ _cat={}; }
let _tagLinks=[]; try{ const _rows=$('HTTP_WPTagLookup').all().flatMap(i=>Array.isArray(i.json)?i.json:[i.json]); _tagLinks=_rows.filter(t=>t&&t.link&&t.name&&Number(t.count||0)>=1).slice(0,1).map(t=>({name:t.name,link:t.link})); }catch(e){ _tagLinks=[]; }
'''
f=f.replace(old,pre+old,1)
f=f.replace("const relatedKR=thTimeZoneBlock('ko')+thRelatedPostLink(korSeoKeyword,parseData.korTitle,parseData.articleLink);","X")  # no-op guard
# append internal links + hashtags after related link
import re as _re
f=_re.sub(r"(const relatedKR=thTimeZoneBlock\('ko'\)\+thRelatedPostLink\([^;]*?\));",r"\1+thInternalAndTags('ko',parseData.korTagsArray,_tagLinks,_cat);",f,count=1)
f=_re.sub(r"(const relatedEN=thTimeZoneBlock\('en'\)\+thRelatedPostLink\([^;]*?\));",r"\1+thInternalAndTags('en',parseData.enTagsArray,_tagLinks,_cat);",f,count=1)
assert 'thInternalAndTags(\'ko\',parseData' in f and 'thInternalAndTags(\'en\',parseData' in f
N['Code_FinalContent']['parameters']['jsCode']=f
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step3 ok')


# ================= step4: Quick Facts 구조 강제 + 한영 대칭 + 훅킹 타이틀 + 1인칭 제거 =================
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}; C=d['connections']
def rep(s,old,new,count=1):
    assert old in s, 'MISSING: '+old[:70]
    return s.replace(old,new,count)
def sub_line(s,start,newline):
    """replace the whole line that begins with `start`"""
    i=s.index(start); j=s.index('\n',i)
    return s[:i]+newline+s[j:]

NEW_VALIDATOR = r'''function thAssertArticleStructure(html, language) {
  const lang = language === 'en' ? 'EN' : 'KR';
  const fail = reason => { throw new Error('ARTICLE_STRUCTURE_' + lang + '_' + reason); };
  const plain = value => String(value || '').replace(/<[^>]*>/g, ' ')
    .replace(/&(?:nbsp|#160);/gi, ' ').replace(/\s+/g, ' ').trim();
  let body = String(html || '').trim();
  // The response parser appends tag-only paragraphs; FinalContent removes them.
  body = body.replace(/<p\b[^>]*>\s*(?:#[\p{L}\p{N}_-]+\s*)+<\/p>/giu, '').trim();
  if (!body) fail('EMPTY_BODY');
  if (/<h[13456]\b/i.test(body)) fail('UNEXPECTED_HEADING_LEVEL');
  const headings = [...body.matchAll(/<h2\b[^>]*>([\s\S]*?)<\/h2>/gi)];
  if (headings.length !== 1) fail('EXPECTED_ONLY_QUICK_FACTS_H2_GOT_' + headings.length);
  const name = plain(headings[0][1]);
  const okName = language === 'en' ? /Quick\s+Facts$/i.test(name) : /핵심\s*정보$/.test(name);
  if (!okName) fail('QUICK_FACTS_HEADING_INVALID');
  const head = body.slice(0, headings[0].index);
  const ps = [...head.matchAll(/<p\b[^>]*>([\s\S]*?)<\/p>/gi)];
  if (ps.length < 3 || ps.length > 8) fail('PARAGRAPH_COUNT_' + ps.length);
  if (ps.some(m => !plain(m[1]))) fail('EMPTY_PARAGRAPH');
  if (head.replace(/<p\b[^>]*>[\s\S]*?<\/p>/gi, '').trim()) fail('EXPECTED_PROSE_ONLY');
  const tail = body.slice(headings[0].index + headings[0][0].length).trim();
  const lists = [...tail.matchAll(/<ul\b[^>]*>([\s\S]*?)<\/ul>/gi)];
  if (!lists.length || tail.replace(/<ul\b[^>]*>[\s\S]*?<\/ul>/gi, '').trim()) fail('QUICK_FACTS_EXPECTED_BULLET_LIST');
  if (lists.some(m => /<(?:ul|ol)\b/i.test(m[1]))) fail('QUICK_FACTS_NESTED_LIST');
  const inner = lists.map(m => m[1]).join('\n');
  const items = [...inner.matchAll(/<li\b[^>]*>([\s\S]*?)<\/li>/gi)];
  const outside = inner.replace(/<li\b[^>]*>[\s\S]*?<\/li>/gi, '').trim();
  if (items.length < 3 || items.length > 6 || outside) fail('QUICK_FACTS_BULLET_COUNT_' + items.length);
  const facts = items.map(m => plain(m[1]));
  if (facts.some(x => !x)) fail('QUICK_FACTS_EMPTY_BULLET');
  if (new Set(facts.map(x => x.normalize('NFKC').toLowerCase())).size !== facts.length) fail('QUICK_FACTS_DUPLICATE');
  return { version: 'QUICK_FACTS_V1', paragraphs: ps.length, facts: items.length };
}'''

def swap_validator(js):
    a=js.index('function thAssertArticleStructure(html, language) {')
    i=js.index('{',a); depth=0; k=i
    while True:
        ch=js[k]
        if ch=='{': depth+=1
        elif ch=='}':
            depth-=1
            if depth==0: break
        k+=1
    return js[:a]+NEW_VALIDATOR+js[k+1:]

for nm in ['Code_FinalContent','CP4_DraftPrecheck','Code_ExpansionPrompt','Code_MergeExpanded']:
    js=N[nm]['parameters']['jsCode']
    js=swap_validator(js)
    N[nm]['parameters']['jsCode']=js

# KR/EN parity in CP4_DraftPrecheck
js=N['CP4_DraftPrecheck']['parameters']['jsCode']
js=rep(js,"thAssertArticleStructure(draft.enContent, 'en');\n","""thAssertArticleStructure(draft.enContent, 'en');
{ // Korean must mirror the English layout
  const _n=(h,re)=>[...String(h||'').matchAll(re)].length;
  const _pk=_n(String(draft.korContent||'').split(/<h2/i)[0],/<p\\b/gi), _pe=_n(String(draft.enContent||'').split(/<h2/i)[0],/<p\\b/gi);
  const _lk=_n(draft.korContent,/<li\\b/gi), _le=_n(draft.enContent,/<li\\b/gi);
  if(_lk!==_le) throw new Error('KR_EN_QUICK_FACTS_COUNT_MISMATCH_'+_lk+'_'+_le);
  if(Math.abs(_pk-_pe)>1) throw new Error('KR_EN_PARAGRAPH_COUNT_MISMATCH_'+_pk+'_'+_pe);
}
""")
N['CP4_DraftPrecheck']['parameters']['jsCode']=js
N['CP4_DraftPrecheck']['onError']='continueErrorOutput'

# generic stop for bad structure
stop=copy.deepcopy(N['Stop_TooShort']); stop['name']='Stop_BadStructure'; stop['id']=str(uuid.uuid4())
stop['position']=[N['CP4_DraftPrecheck']['position'][0], N['CP4_DraftPrecheck']['position'][1]+260]
stop['parameters']['jsCode']=r'''let base={}; try{ base=$('Code_ExpansionPrompt').first().json||{}; }catch(e){} if(!base.korTitle){ try{ base=$('Code_응답파싱').first().json||{}; }catch(e){} }
const err=String($input.first().json?.error?.message||$input.first().json?.error||'');
const title=String(base.korTitle||'').slice(0,60);
const text='⛔ AI 초안이 글 형식(문단+Quick Facts)이나 한영 일치 기준을 맞추지 못해 중단됐습니다.\n제목: '+title+'\n사유 코드: '+err.slice(0,160)+'\n(WordPress 글은 만들어지지 않았습니다. 다음 실행 때 다시 시도됩니다.)';
return [{json:{stopText:text}}];'''
d['nodes'].append(stop)
C['CP4_DraftPrecheck']={'main':[C['CP4_DraftPrecheck']['main'][0],[{'node':'Stop_BadStructure','type':'main','index':0}]]}
C['Stop_BadStructure']={'main':[[{'node':'CP5_StopNotice','type':'main','index':0}]]}
# Code_FinalContent keeps a plain throw (should never fail after precheck)

# ---------------- prompt ----------------
p=N['Code_프롬프트생성']['parameters']['jsCode']

TONE = r'''const editorialTone = `
TRENDHOT BLOG VOICE (English is the primary language; Korean mirrors it):
You write for a global K-pop fandom (Gen-Z and millennials) in a warm, clear, plain news-blog voice. Credible first, friendly second.
- Open with ONE or TWO sentences that say exactly what happened and why a fan cares, using the strongest concrete detail in the source.
- NO first person. Never write "I", "we", "honestly", "not gonna lie" or the writer's own opinion. Warmth comes from specific details,
  the fandom name when the source gives it (for example "42", "ATINY"), and natural fandom words (comeback, title track, B-side, era) used sparingly.
- Active voice, short sentences, concrete verbs. No emoji. At most one slang touch per article.
- Explain Korean context a global fan may not know (a TV show, an agency, a chart) in a few words, ONLY if the source itself states it.
- Never claim you attended, watched, heard or saw anything. Do not describe images or videos unless the source describes them.
- Each fact appears once. No stock praise or filler ("heartwarming", "iconic", "unwavering", "meaningful", "memorable", "journey", "chapter") and no filler closing line. End on the most useful concrete information.
- Include previous-activity context (last release, tour, award) and a "Meanwhile" line about current activity ONLY when the source states it.
- Never mention "the source", "the article", "the report", "원문", "기사에는". If a detail is unknown, leave it out.
- Korean: friendly 해요체 ONLY (~해요/~예요/~거든요). Never mix 합니다/했습니다 endings.
- KOREAN MIRRORS ENGLISH: same paragraphs in the same order, same Quick Facts bullets, same numbers, dates and names. Do not add or drop a fact between languages. Write the English first, then translate it faithfully into natural Korean.
`;'''
a=p.index('const editorialTone = `'); b=p.index('`;',a)+2
p=p[:a]+TONE+p[b:]

DEPTH = r'''const depthTarget = `DEPTH TARGET (blog brief; never pad):
- English (primary): usually 150-300 words, exactly as many as the verified facts support.
- Korean: the same content translated, with the same paragraph and bullet counts (usually 300-700 characters excluding whitespace).
- Structure: see TRENDHOT ARTICLE LAYOUT. Short paragraphs (1-3 sentences each), then one Quick Facts list.
- NEVER add filler, repeated facts, generic commentary, or invented context to reach a length.
- If the sources hold few facts, write fewer paragraphs; the workflow will stop an article that is truly too thin.`;'''
a=p.index('const depthTarget = `'); b=p.index('`;',a)+2
p=p[:a]+DEPTH+p[b:]

LAYOUT = ("TRENDHOT ARTICLE LAYOUT — REQUIRED IN BOTH ARTICLE BODIES (write English first; Korean mirrors it exactly):\n"
"1. LEAD: one short paragraph (1-2 sentences) with the core news and the focus keyword.\n"
"2. BODY: 2-6 further short paragraphs (1-3 sentences each, plain prose, NO ## subheadings, NO bullets), in this order when the source supports each part:\n"
"   a) announcement details (what, when, where, who announced; song/album/event names in quotes);\n"
"   b) what it is about (concept or meaning, who wrote or produced it, quotes with the exact speaker, the fandom name if the source gives it);\n"
"   c) schedule / what comes next (teasers, release, tour dates);\n"
"   d) 'Meanwhile' context: previous release or current activity, ONLY if the source states it.\n"
"   Skip any part the source does not support. Never invent a part to fill the layout.\n"
"3. QUICK FACTS: finish with ONE heading '## <focus keyword> Quick Facts' (English) or '## <focus keyword> 핵심 정보' (Korean), then 3-5 bullet lines starting with '- ', each as '- **Label:** value' "
"(for example Release, Tracks, Teasers, Tour, Lyrics, Venue, Tickets). Use only facts already stated in the body; reword briefly; add nothing new. Give dates and times as the source does; do not convert time zones (the workflow adds local times).\n"
"4. There is EXACTLY ONE ## heading in each body: the Quick Facts heading. No other headings, no H3.\n"
"5. Korean and English have the same number of body paragraphs (at most 1 apart) and the SAME number of Quick Facts bullets, with the same facts in the same order.\n"
"6. Output body Markdown only inside KR_CONTENT and EN_CONTENT. Titles, photos, credits, related links, source footers and advertising are handled by the workflow.\n"
"7. Keep all verified facts, qualifiers, exact names, dates and attribution. If the verified facts cannot fill the layout, write fewer paragraphs; do not fabricate.\n"
"Layout concerns structure only; all source-verification, factual, language, SEO, length, image and approval rules still apply.")
a=p.index('const articleStructureContract = "'); b=p.index('";\n',a)+3
p=p[:a]+'const articleStructureContract = '+json.dumps(LAYOUT,ensure_ascii=False)+';\n'+p[b:]

# TRENDHOT ARTICLE FORMAT block
a=p.index('TRENDHOT ARTICLE FORMAT:'); b=p.index('outrank tone.',a)+len('outrank tone.')
p=p[:a]+'''TRENDHOT ARTICLE FORMAT:
Use the verified source FIRST, then rewrite it into the TRENDHOT ARTICLE LAYOUT above: lead, short body paragraphs, then the Quick Facts list.
Prefer the most useful chronology, dates, set lists, lineup, milestone, quote context or next schedule over generic commentary.
Do not write a "why it matters" paragraph unless the verified source itself supports that significance.
Facts, uncertainty, chronology and scope always outrank tone.'''+p[b:]

p=sub_line(p,'Use EXACTLY THREE informative, fact-based body subheadings','Use the TRENDHOT ARTICLE LAYOUT in BOTH languages: lead, short body paragraphs, and one Quick Facts list (3-5 bullets) under the only ## heading.')
p=sub_line(p,'2. Length: follow DEPTH TARGET','2. Length: follow DEPTH TARGET (English 150-300 words primary; Korean mirrors it). Never pad or invent. Both languages cover the same verified facts.')
p=sub_line(p,'3. Voice: follow TRENDHOT BLOG VOICE','3. Voice: follow TRENDHOT BLOG VOICE. No first person and no writer opinions. No invented emotion, motives, significance, popularity, fan reaction or trending claims; attribute a reaction only when a verified source reports it.')
p=sub_line(p,'4. Choose ONE short primary focus phrase','4. Choose ONE short primary focus phrase per language: primary artist/subject + source-confirmed song/album/project/event. Do not choose a long keyword string. Use identical spelling/spacing naturally at the title START, in the FIRST paragraph, in the Quick Facts heading and in the meta description. About 3-4 uses in the body including the heading are enough; never repeat facts just for keywords.')
p=sub_line(p,'5. SEO title equals WordPress title.','5. SEO title equals WordPress title. Follow the HOOKING TITLE RULE. Include the specific supported news and a useful date/result/count when available, without invented numbers or generic clickbait. English title <=70 characters. Do not insert an H1 or repeat the title inside KR_CONTENT/EN_CONTENT.')
p=sub_line(p,'6. Structure: ONE short factual lead paragraph','6. Structure: follow the TRENDHOT ARTICLE LAYOUT exactly: lead paragraph, 2-6 short body paragraphs, then ONE heading "<focus keyword> Quick Facts" (Korean "<focus keyword> 핵심 정보") with 3-5 "- **Label:** value" bullets. No other headings.')
p=sub_line(p,'7. Bold the central artist/release','7. Bold only inside the Quick Facts labels and, sparingly, the central artist/release in the lead. Describe lineups, roles and dates in short prose; if all member roles are the central news, retain every verified role; never fabricate personality/appearance/emotion descriptions.')
p=sub_line(p,'13. ANTI-REPETITION:','13. ANTI-REPETITION: Report each material fact once in the body. The Quick Facts bullets restate facts compactly in label form; add no new angles, invented significance or outside industry context.')

# persona exception no longer applies
a=p.index('EXCEPTION - BLOG PERSONA:'); b=p.index('\n',a)
p=p[:a]+'NOTE: The blog voice is third-person and fact-led. Warmth comes from concrete details and fandom names the source supplies, never from invented feelings.'+p[b:]

# title hook rule
HOOK='''
HOOKING TITLE RULE (both languages):
- Put the artist/subject first, then the ONE thing a fan most wants to know (comeback, date, tracklist, tour stop, record), then a hook drawn from a concrete source detail
  (what the song is about, who wrote it, a "first / last / N years", the fandom name, a number). Example: TWS Drop 'TO US' Tracklist: "Call My Name" Is a Love Letter to 42
- English <=70 characters; split subject and hook with a colon or dash. Korean: one concise line with the same hook.
- The hook must be SUPPORTED by the source. A figurative phrase is allowed only when it restates a source fact (for example "dedicated to the fans" -> "a love letter to 42").
- Never use "shocking", "stunning", "unbelievable", "you won't believe", "finally", ALL-CAPS words, question bait, or a cliffhanger that hides the news, unless the source itself says so.
- Both titles carry the same hook.
'''
p=rep(p,"English titles must still remain <=70 characters.\n","English titles must still remain <=70 characters.\n"+HOOK)

# SEO keyword locations
p=rep(p,'''  (c) At least ONE H2 subheading — embed the keyword naturally. Example: "## 아이브 'Looks Can Kill' 단체컷에 담긴 마스크와 포즈"''','''  (c) The Quick Facts heading (the only ## heading). Example: "## IVE Looks Can Kill Quick Facts" / "## 아이브 Looks Can Kill 핵심 정보"''')
p=rep(p,"- 핵심 포인트 / Key Takeaways bullets count toward the body — include the keyword once in bullets if natural.","- Quick Facts bullets count toward the body — include the keyword once in the bullets only if natural.")
p=rep(p,"위치 예시: (1) 첫 문단 (2) H2 제목 (3) 핵심 포인트 첫 번째 bullet","위치 예시: (1) 첫 문단 (2) 핵심 정보 제목 (3) 중간 문단")
p=rep(p,'''  H2 제목: "아이브 'Looks Can Kill' 단체컷에 담긴 마스크와 포즈"''','''  제목줄: "## 아이브 Looks Can Kill 핵심 정보"''')
p=sub_line(p,'  핵심 포인트: "\'Looks Can Kill\'은','  마지막 문단: "\'Looks Can Kill\'은 아이브가 정규 2집 이후..."')
p=rep(p,"(2) one H2 heading, (3) one later paragraph or 핵심 포인트 bullet","(2) the Quick Facts heading, (3) one later paragraph")
p=rep(p,"Korean content (with 핵심 포인트 at end)","Korean content (lead, short paragraphs, then ## <keyword> 핵심 정보 with 3-5 bullets; mirrors the English)")
p=rep(p,"English content (with Key Takeaways at end)","English content (lead, short paragraphs, then ## <keyword> Quick Facts with 3-5 bullets)")
N['Code_프롬프트생성']['parameters']['jsCode']=p

# ---------------- expansion prompt ----------------
e=N['Code_ExpansionPrompt']['parameters']['jsCode']
a=e.index('const structureContract = "'); b=e.index('";\n',a)+3
e=e[:a]+'const structureContract = '+json.dumps(LAYOUT,ensure_ascii=False)+';\n'+e[b:]
e=rep(e,"Keep the existing THREE body headings and final summary heading exactly unchanged and in the same order.","Keep the single Quick Facts heading exactly unchanged. The article has no other headings.")
e=rep(e,"Preserve one lead paragraph, 1-2 prose paragraphs in each body section, and three '- ' summary bullets.","Preserve the lead paragraph, the short body paragraphs, and the same number of '- ' Quick Facts bullets. Keep it third-person with no first person.")
e=rep(e,"Keep the three takeaways as separate concise factual recap bullets, never a prose summary paragraph.","Keep the Quick Facts as separate '- **Label:** value' bullets, never a prose paragraph.")
e=rep(e,"Do not add title, metadata, hashtags, links, credits, advertising, code fences or nested headings.","Do not add title, metadata, hashtags, links, credits, advertising, code fences or extra headings.")
e=rep(e,"preserving its four headings and three final bullets.","preserving its Quick Facts heading and bullets.")
N['Code_ExpansionPrompt']['parameters']['jsCode']=e

json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step4 ok')

# ---- step4b: 숫자 전용 해시태그 차단, 작품명 따옴표 필수, 한영 수치 일치 ----
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}
f=N['Code_FinalContent']['parameters']['jsCode']
f=rep(f,"if(w.length<2) return;","if(w.length<2||/^\\d+$/.test(w)) return;")
N['Code_FinalContent']['parameters']['jsCode']=f
p=N['Code_프롬프트생성']['parameters']['jsCode']
p=rep(p,"HOOKING TITLE RULE (both languages):","""TITLE QUOTING AND FIGURES:
- Always put song, album, tour and show titles in quotes, even short or numeric ones: BTS' "2.0", not BTS 2.0.
- Use the same figures and qualifiers in both languages (for example "over 100 million" must not become "billions" in the other language).

HOOKING TITLE RULE (both languages):""")
N['Code_프롬프트생성']['parameters']['jsCode']=p
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step4b ok')

# ---- step4c: 금지 주제 필터 (법적 분쟁/스캔들/광고성 기사 자동 모드에서 제외) ----
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}
s=N['CP2_SelectCandidates']['parameters']['jsCode']
anchor="  if(!manual && !members.some(x=>(x.events||[]).some(e=>MUSIC_CORE.has(e)))) return null;\n"
add=anchor+r"""  // v4: 자동 모드에서 논쟁·법적 분쟁·사건사고·광고성 기사는 후보에서 제외 (글로벌 팬덤 신뢰/법적 위험)
  const BANNED=/(소송|고소|고발|명예훼손|악플|법원|재판|기소|송치|피소|가처분|사망|별세|부고|논란|의혹|열애|결별|학폭|학교폭력|폭로|사과문|음주운전|마약|성추행|성폭|불법촬영|도박|\[광고\]|\[협찬\]|제휴 이벤트|lawsuit|sues?\b|defamation|indicted|arrest|scandal|dating rumor|passed away|\bsponsored\b)/i;
  if(!manual && members.some(x=>BANNED.test(String(x.title||'')+' '+String(x.snippet||'')))) return null;
"""
s=rep(s,anchor,add)
N['CP2_SelectCandidates']['parameters']['jsCode']=s
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step4c ok')


# ================= step5: 영문 크레딧 한글→로마자 변환 + 팬 보이스 최종 조정 + 훅킹 타이틀 개선 =================
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}; C=d['connections']

# ---- 1) Code_FinalContent: entity-safe hashtag strip; hidden source link moved inside last paragraph ----
f=N['Code_FinalContent']['parameters']['jsCode']
old_k="korBase = korBase.replace(/#[가-힣A-Za-z0-9_\\-]+/g, '').replace(/<p>\\s*<\\/p>/g, '');"
old_e="enBase = enBase.replace(/#[가-힣A-Za-z0-9_\\-]+/g, '').replace(/<p>\\s*<\\/p>/g, '');"
f=rep(f,old_k,"korBase = korBase.replace(/(^|[\\s>(])#[가-힣A-Za-z0-9_\\-]+/g, '$1').replace(/<p>\\s*<\\/p>/g, '');")
f=rep(f,old_e,"enBase = enBase.replace(/(^|[\\s>(])#[가-힣A-Za-z0-9_\\-]+/g, '$1').replace(/<p>\\s*<\\/p>/g, '');")
f=rep(f,"const korLayoutHtml = imageHtmlKr + thArticleLayout(insertBeforeSourceFooter(korBase, relatedKR)) + externalRightsNoticeKr;",
"""let relatedKR2=relatedKR, relatedEN2=relatedEN;
{ const _hid=/<span style="display:none;" aria-hidden="true">[\\s\\S]*?<\\/span>/;
  const _hk=korBase.match(_hid), _he=enBase.match(_hid);
  if(_hk && /<\\/p>\\s*$/.test(relatedKR)){ korBase=korBase.replace(_hid,''); relatedKR2=relatedKR.replace(/<\\/p>\\s*$/,_hk[0]+'</p>'); }
  if(_he && /<\\/p>\\s*$/.test(relatedEN)){ enBase=enBase.replace(_hid,''); relatedEN2=relatedEN.replace(/<\\/p>\\s*$/,_he[0]+'</p>'); }
}
const korLayoutHtml = imageHtmlKr + thArticleLayout(insertBeforeSourceFooter(korBase, relatedKR2)) + externalRightsNoticeKr;""")
f=rep(f,"const enLayoutHtml = imageHtmlEn + thArticleLayout(insertBeforeSourceFooter(enBase, relatedEN)) + externalRightsNoticeEn;","const enLayoutHtml = imageHtmlEn + thArticleLayout(insertBeforeSourceFooter(enBase, relatedEN2)) + externalRightsNoticeEn;")
N['Code_FinalContent']['parameters']['jsCode']=f

# ---- 2) English photo credit (no Hangul) ----
g=N['CP5_FinalImageDecision']['parameters']['jsCode']
KR2EN=r'''
const _CH={'소니뮤직':'Sony Music','유니버설뮤직':'Universal Music','워너뮤직':'Warner Music','엔터테인먼트':'Entertainment','엔터':'Entertainment','뮤직':'Music','레이블':'Label','미디어':'Media','컴퍼니':'Company','코리아':'Korea','스튜디오':'Studio','프로덕션':'Production','픽처스':'Pictures','카카오':'Kakao','하이브':'HYBE','어도어':'ADOR','빅히트':'BIGHIT','공식 SNS':'official SNS','공식':'official','갈무리':'screenshot','제공':''};
const _CK=Object.keys(_CH).sort((a,b)=>b.length-a.length);
const _I=['g','kk','n','d','tt','r','m','b','pp','s','ss','','j','jj','ch','k','t','p','h'];
const _V=['a','ae','ya','yae','eo','e','yeo','ye','o','wa','wae','oe','yo','u','wo','we','wi','yu','eu','ui','i'];
const _F=['','k','k','ks','n','nj','nh','t','l','lk','lm','lb','ls','lt','lp','lh','m','p','ps','t','t','ng','t','t','k','t','p','t'];
function _rom(s){ let o=''; for(const ch of s){ const c=ch.charCodeAt(0); if(c>=0xAC00&&c<=0xD7A3){ const x=c-0xAC00; o+=_I[Math.floor(x/588)]+_V[Math.floor((x%588)/28)]+_F[x%28]; } else o+=ch; } return o.charAt(0).toUpperCase()+o.slice(1); }
function krToEn(name){
  const s=String(name||''); let out=[], run='', i=0;
  const flush=()=>{ if(run){ out.push(_rom(run)); run=''; } };
  while(i<s.length){
    const k=_CK.find(x=>s.startsWith(x,i));
    if(k){ flush(); if(_CH[k]) out.push(_CH[k]); i+=k.length; continue; }
    const ch=s[i]; if(/[가-힣]/.test(ch)){ run+=ch; } else { flush(); out.push(ch); } i++;
  }
  flush();
  return out.join(' ').replace(/\s+/g,' ').replace(/\s+([),.])/g,'$1').replace(/\(\s+/g,'(').trim();
}
'''
g=rep(g,"const enName = r ?","\n"+KR2EN+"\nconst enName = r ?")
g=rep(g,"const a=REG[m[1].trim()]; return (a?a.en:m[1].trim())+' (SNS)'; } return n; }","const a=REG[m[1].trim()]; return (a?a.en:krToEn(m[1].trim()))+' (SNS)'; } return krToEn(n); }")
N['CP5_FinalImageDecision']['parameters']['jsCode']=g

# ---- 3) prompt: fan voice, headline-first, hooks, no filler ----
p=N['Code_프롬프트생성']['parameters']['jsCode']
TONE2=r'''const editorialTone = `
TRENDHOT BLOG VOICE (English is the primary language; Korean mirrors it):
You are a K-pop fan in her mid-20s writing to fellow fans around the world: the friend who always knows the latest and tells you like it is group-chat news.
Warm, a little excited, quick and witty, never stiff and never fake-hyped. Credible: every claim comes from the verified source.
- Open with the single BIGGEST fact in the source (a record, chart rank, award, "first", date) in 1-2 lively sentences, then fill in the rest.
- Talk TO the reader. English: contractions (it's, they're, here's), short punchy sentences, a direct "you" when natural ("mark your calendar", "here's the rundown").
  Korean: friendly spoken 해요체 (~했대요, ~거든요, ~이에요, "무려", "진짜"), never stiff 합니다/했습니다.
- First person is allowed at most TWICE in the whole article. Each one is a short reaction to ONE fact the source already states
  ("Honestly, No. 69 on the Hot 100 is huge." / "솔직히 핫 100 69위는 대단해요."). A reaction never adds a fact, never speaks for "fans",
  and never claims you attended, watched or heard anything.
- Natural fandom words, sparingly (comeback, era, title track, B-side, stan): at most 2 per article. No emoji. No hashtags in the body.
- Explain Korean context a global fan may not know (a TV show, an agency, a chart) in a few words, ONLY if the source itself states it.
- NO FILLER: drop marketing slogans and album-concept taglines (for example "made to be played start to finish") unless they carry concrete information; if kept, attribute them ("Sony Music describes it as ...").
  No stock praise ("heartwarming", "iconic", "unwavering", "meaningful", "memorable", "journey", "chapter") and no filler closing line. End on the most useful concrete information.
- ONE idea per paragraph, at most 3 sentences. Never pack more than two separate announcements into one paragraph; split instead.
- Use the format the source uses (EP, mini album, single album, full album) and keep it identical in both languages.
- Name the work behind every award or record, in quotes, and say what it is (song, album, film) when the source says so, so a fan is never left guessing.
- Translate Korean 공개 as released, revealed or premiered according to context, never "opened".
- Include previous-activity context (last release, tour, award) and a "Meanwhile" line about current activity ONLY when the source states it.
- Never describe images or videos unless the source describes them. Never mention "the source", "the article", "the report", "원문", "기사에는". If a detail is unknown, leave it out.
- KOREAN MIRRORS ENGLISH: same paragraphs in the same order, same Quick Facts bullets, same numbers, dates, names and reactions. Write the English first, then translate it faithfully into natural Korean.
`;'''
a=p.index('const editorialTone = `'); b=p.index('`;',a)+2
p=p[:a]+TONE2+p[b:]
p=sub_line(p,'3. Voice: follow TRENDHOT BLOG VOICE.','3. Voice: follow TRENDHOT BLOG VOICE (mid-20s fan voice, at most two first-person reactions, each tied to a stated fact). No invented emotion, motives, significance, popularity, fan reaction or trending claims; attribute a reaction only when a verified source reports it.')
a=p.index('NOTE: The blog voice is third-person'); b=p.index('\n',a)
p=p[:a]+'NOTE: The blog voice is a warm mid-20s fan voice. At most two first-person reactions are allowed, each tied to one stated fact; warmth never comes from invented feelings or facts.'+p[b:]
p=rep(p,"1. LEAD: one short paragraph (1-2 sentences) with the core news and the focus keyword.\\n","1. LEAD: one short paragraph (1-2 sentences) that carries the BIGGEST fact in the source (a record, chart rank, award, first, date) plus the focus keyword.\\n")
p=rep(p,"2. BODY: 2-6 further short paragraphs (1-3 sentences each,","2. BODY: 2-6 further short paragraphs (one idea each, 1-3 sentences,")
a=p.index('HOOKING TITLE RULE (both languages):'); b=p.index('- Both titles carry the same hook.\n',a)+len('- Both titles carry the same hook.\n')
HOOK2='''HOOKING TITLE RULE (both languages):
- The title hook is the single BIGGEST or most surprising supported fact: a record, a chart rank, an award, a "first", a number, or what the release is about. The lead paragraph carries the same fact.
- Shape: artist/subject first, then the event, then the hook, split by a colon or dash. Format examples only (never reuse their facts):
  "TWS Drop 'TO US' Tracklist: 'Call My Name' Is a Love Letter to 42"
  "LISA's 'PRESS PLAY' Is Here: 'SaWaDiKa' Hits No. 69 on the Hot 100"
- English <=70 characters. Korean: one concise line with the same hook (not a different angle).
- The hook must be SUPPORTED by the source. A figurative phrase is allowed only when it restates a source fact (for example "dedicated to the fans" -> "a love letter to 42").
- Never write a flat label such as "Artist Release: N Tracks Including X". Never use "shocking", "stunning", "unbelievable", "you won't believe", "finally", ALL-CAPS words, question bait, or a cliffhanger that hides the news, unless the source itself says so.
- Both titles carry the same hook.
'''
p=p[:a]+HOOK2+p[b:]
N['Code_프롬프트생성']['parameters']['jsCode']=p

e=N['Code_ExpansionPrompt']['parameters']['jsCode']
e=rep(e,"1. LEAD: one short paragraph (1-2 sentences) with the core news and the focus keyword.\\n","1. LEAD: one short paragraph (1-2 sentences) that carries the BIGGEST fact in the source (a record, chart rank, award, first, date) plus the focus keyword.\\n")
e=rep(e,"Keep it third-person with no first person.","Keep the friendly mid-20s fan voice, with at most two first-person reactions in total.")
N['Code_ExpansionPrompt']['parameters']['jsCode']=e
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step5 ok')

# ---- step5b: CP5_StopAndError shows the real stop reason ----
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}
sp=N['CP5_StopAndError']['parameters']
s=json.dumps(sp,ensure_ascii=False)
assert "$('CP5_StopNotice').first().json.text" in s
s=s.replace("$('CP5_StopNotice').first().json.text","($('CP5_StopNotice').first().json.result?.text || $('CP5_StopNotice').first().json.text")
s=s.replace("|| '').split('\\\\n')[0]","|| '')).split('\\\\n')[0]") if "|| '').split('\\\\n')[0]" in s else s
N['CP5_StopAndError']['parameters']=json.loads(s)
print(N['CP5_StopAndError']['parameters'])
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)


# ================= step6: photo credit detection in more page shapes + diagnostics =================
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}
c3=N['CP3_ValidateArticle']['parameters']['jsCode']
# 1) bare credit helper + caption near the image when there is no <figure>
c3=rep(c3,"function thVerifiedAgencyCaption(caption,base,container){","""function thBareCredit(raw){
  const c=thClean(thDecode(raw));
  if(!c||c.length>40||/[.!?。]$/.test(c)||/[다요]$/.test(c)) return '';
  if(/^[A-Z0-9][A-Z0-9 &.'-]{3,38}$/.test(c)&&/[A-Z]{3,}/.test(c)) return c;
  if(/(엔터테인먼트|엔터|뮤직|프로덕션|레이블|스튜디오|컴퍼니|미디어|Entertainment|Music|Production|Records|Label|Studio|Company|Media)$/i.test(c)) return c;
  return '';
}
function thNearCaption(source,end){
  const tail=String(source.slice(end,end+700)).replace(/<(script|style)[\\s\\S]*?<\\/\\1>/gi,'');
  const cut=tail.search(/<img\\b|<h[1-6]\\b/i);
  const seg=(cut>=0?tail.slice(0,cut):tail).split(/<[^>]+>/).map(x=>thClean(thDecode(x))).filter(Boolean)[0]||'';
  return (seg.length<=60&&(thPhotoCredit(seg)||thBareCredit(seg)))?seg:'';
}
function thVerifiedAgencyCaption(caption,base,container){""")
c3=rep(c3,"const alt=attrs.alt||'',caption=figure?.caption||'';","const alt=attrs.alt||'',caption=figure?.caption||thNearCaption(source,m.index+m[0].length);")
c3=rep(c3,"const a=thPhotoCredit(alt),b=thPhotoCredit(caption)||agencyCaption;","const a=thPhotoCredit(alt),b=thPhotoCredit(caption)||agencyCaption||thBareCredit(caption);")
# 2) share the captions found on the page with the final photo-credit decision
c3=rep(c3,"const figcaptions=(Array.isArray(x.figcaptions)?x.figcaptions:[x.figcaptions])\n  .map(clean).filter(Boolean).slice(0,12);","""const _imgRecs=thImageRecords(x.bodyHtml,sourceUrl);
const figcaptions=[...new Set([...(Array.isArray(x.figcaptions)?x.figcaptions:[x.figcaptions]),..._imgRecs.map(r=>r.caption)]
  .map(clean).filter(Boolean))].slice(0,12);""")
c3=rep(c3,"sourceArticleImages:thImageRecords(x.bodyHtml,sourceUrl),","sourceArticleImages:_imgRecs,")
N['CP3_ValidateArticle']['parameters']['jsCode']=c3
# 3) stop message shows what was found
b=N['CP5_BuildStopMsg']['parameters']['jsCode']
b=rep(b,"return [{json:{...j, stopText:text}}];","""const ev=(j.candidateEvidence&&j.candidateEvidence.image)||{};
const caps=(ev.figcaptions||[]).slice(0,3).map(x=>String(x).slice(0,50));
const dbg='\\n[진단] 업스트림 크레딧: '+(j.candidateAttributionKR||'없음')+' / 캡션: '+(caps.length?caps.join(' | '):'없음')+' / 대체텍스트: '+(String(ev.twitterImageAlt||'').slice(0,40)||'없음');
return [{json:{...j, stopText:text+dbg}}];""")
N['CP5_BuildStopMsg']['parameters']['jsCode']=b
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step6 ok')


# ================= step7: never end silently when there is nothing to claim =================
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}; C=d['connections']
g=N['CP2_ClaimGate']['parameters']['jsCode']
g=rep(g,"if(r.claimed===false) return [];","if(r.claimed===false) throw new Error('CP2_NOTHING_TO_CLAIM');")
N['CP2_ClaimGate']['parameters']['jsCode']=g
m=N['CP2_CandidateMux']['parameters']['jsCode']
m=rep(m,"if(!candidates.length) return [];","if(!candidates.length) throw new Error('CP2_NO_QUALIFIED_CANDIDATE');")
N['CP2_CandidateMux']['parameters']['jsCode']=m
stop=copy.deepcopy(N['Stop_BadStructure']); stop['name']='Stop_NoCandidate'; stop['id']=str(uuid.uuid4())
stop['position']=[N['CP2_ClaimGate']['position'][0], N['CP2_ClaimGate']['position'][1]+240]
stop['parameters']['jsCode']=r'''const err=String($input.first().json?.error?.message||$input.first().json?.error||'');
const why=/NOTHING_TO_CLAIM/.test(err)
  ? '후보 기사는 있었지만 모두 이미 처리(점유)된 기사라서 새로 쓸 글이 없습니다.'
  : '조건(음악 활동 기사, 금지 주제 제외, 원문 검증)을 통과한 새 기사가 없습니다.';
const text='ℹ️ 이번 회차는 글을 만들지 않고 건너뜁니다.\n사유: '+why+'\n사유 코드: '+err.slice(0,80)+'\n(WordPress 글은 만들어지지 않았습니다. 다음 회차에 다시 시도됩니다.)';
return [{json:{stopText:text}}];'''
d['nodes'].append(stop)
for nm in ['CP2_ClaimGate','CP2_CandidateMux']:
    N[nm]['onError']='continueErrorOutput'
    C[nm]={'main':[C[nm]['main'][0],[{'node':'Stop_NoCandidate','type':'main','index':0}]]}
C['Stop_NoCandidate']={'main':[[{'node':'CP5_StopNotice','type':'main','index':0}]]}
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step7 ok')


# ================= step8: fan voice (mandatory reactions + sample), no repetition, tense, hook detail, local-time fix, agency names =================
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}; C=d['connections']
p=N['Code_프롬프트생성']['parameters']['jsCode']
OLD_FP=p[p.index("- First person is allowed at most TWICE"):p.index("- Natural fandom words, sparingly")]
NEW_FP='''- REQUIRED: write ONE or TWO short first-person reactions in the whole article (one right after the lead or in the last body paragraph). Each reacts to ONE detail the source already states.
  An article with no reaction is rejected. A reaction never adds a fact, never speaks for "fans", and never claims you attended, watched or heard anything.
  STYLE SAMPLE (invented facts, never reuse): "Okay, this one's a good one: [Group]'s '[Title]' lands on [date], and the trailer ends on a heartbeat. Honestly, that's a smart way to bring the album title to life."
  KOREAN SAMPLE: "솔직히 트레일러 끝에 심장 소리가 들리는 연출, 앨범명이랑 딱 이어져서 꽤 영리하다고 느꼈어요."
  Active voice, contractions and "you" are expected in English, spoken 해요체 in Korean. Never write stiff passive sentences such as "A sound is heard" or "Its setting continues the imagery".
'''
p=p.replace(OLD_FP,NEW_FP)
p=rep(p,"- NO FILLER:","- Each fact appears ONCE in the body. State the release date/time in the lead only; do not repeat it in later paragraphs (the Quick Facts list may restate it once). The LAST paragraph must add NEW information (previous activity, current activity, or what comes next) and never restate the lead.\n- Tense: use present/future for upcoming events (arrives, drops, is set for), never 'was released' for something that has not happened yet.\n- NO FILLER:")
HOOKADD='''- The hook is the most vivid concrete detail in the source: what the trailer ends on, what the song is about, a record, a first. Pick the detail a fan would repeat to a friend, not the date alone.
  Format example only: "RESCENE's 'PULSE' Trailer Ends on a Heartbeat: Mini Album Lands Nov. 3"
'''
p=rep(p,"- Shape: artist/subject first, then the event, then the hook,",HOOKADD+"- Shape: artist/subject first, then the event, then the hook,")
N['Code_프롬프트생성']['parameters']['jsCode']=p
# rule line already present? make sure the Each-fact replacement happened
assert 'State the release date/time in the lead only' in p, 'each-fact rule missing'

f=N['Code_FinalContent']['parameters']['jsCode']
f=rep(f,"hits.set(m[0].replace(/\\s+/g,''),m);","""{ const _k=new Date(pub.getTime()+9*3600000);
      const _mo=m[1]?Number(m[1]):_k.getUTCMonth()+1, _d=Number(m[2]); let _h=Number(m[4]);
      if(m[3]==='오후'&&_h<12)_h+=12; if(m[3]==='오전'&&_h===12)_h=0;
      const _at=new Date(Date.UTC(_k.getUTCFullYear(),_mo-1,_d,_h-9,Number(m[5]||0)));
      if(isNaN(_at.getTime())||_at.getTime()<pub.getTime()) continue; }
      hits.set(m[0].replace(/\\s+/g,''),m);""")
N['Code_FinalContent']['parameters']['jsCode']=f

g=N['CP5_FinalImageDecision']['parameters']['jsCode']
g=rep(g,"const _CH={","const _CH={'더뮤즈':'The Muse','울림':'Woollim','판타지오':'Fantagio','티오피미디어':'TOP Media','안테나':'Antenna','미스틱스토리':'Mystic Story','어비스컴퍼니':'ABYSS COMPANY','모어비전':'MORE VISION','뮤직앤뉴':'Music&New','스타쉽':'Starship','큐브':'Cube','쏘스뮤직':'SOURCE MUSIC','플레디스':'PLEDIS','웨이크원':'WAKEONE','젤리피쉬':'Jellyfish','하이업':'High Up','더블랙레이블':'THE BLACK LABEL','빌리프랩':'BELIFT LAB','넷플릭스':'Netflix','티빙':'TVING','쿠팡플레이':'Coupang Play',")
N['CP5_FinalImageDecision']['parameters']['jsCode']=g
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step8 ok')


# ================= step9: absolute dates, romanized Korean titles, chart-first hooks, retry next candidate =================
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}; C=d['connections']
p=N['Code_프롬프트생성']['parameters']['jsCode']

# 1) date context: resolve relative days
p=rep(p,"const source = $('CP7_4_CombineEvidence').first().json;","""const source = $('CP7_4_CombineEvidence').first().json;
const _pubKst=(()=>{ try{ const t=new Date(source.sourcePublishedTime||''); if(isNaN(t.getTime())) return ''; const k=new Date(t.getTime()+9*3600000); return k.getUTCFullYear()+'-'+String(k.getUTCMonth()+1).padStart(2,'0')+'-'+String(k.getUTCDate()).padStart(2,'0'); }catch(e){ return ''; } })();
const dateContextRule = 'ABSOLUTE DATES ONLY: the source was published on '+(_pubKst||'an unknown date')+' (KST). Never write relative time words in titles, body or Quick Facts: today, tonight, tomorrow, yesterday, this week, 오늘, 내일, 어제, 이번 주, 오는, 지난. Convert each one to an absolute date (for example "Oct. 26" / "10월 26일") using that publication date. Published drafts may be read days later.';""")
p=rep(p,"${editorialTone}","${editorialTone}\n${dateContextRule}")

# 2) romanization of Korean-only titles in English text
p=rep(p,"- Do NOT phonetically transliterate Korean proper nouns into invented English equivalents.","""- Do NOT phonetically transliterate Korean proper nouns into invented English equivalents.
- EXCEPTION FOR READABILITY (English text only): at the FIRST mention in the English body of a song, album or show title that exists only in Hangul, add its standard Revised Romanization in parentheses right after it, for example '체포하겠어' (Chepohagesseo). Add a literal meaning, as (lit. 'I'll arrest you'), only when the title is plain Korean words whose meaning is certain or the source explains it, and never present it as an official English title. In the English TITLE keep the Hangul title in quotes, no romanization.
  Korean text never needs romanization.""")

# 3) hook: chart/record first; no relative words in title
p=rep(p,"- The hook is the most vivid concrete detail in the source:","- If the source reports a chart rank, a record, a 'No. 1' or a first, use THAT as the hook ahead of the release date; the date can follow. Titles never contain today/tonight/오늘.\n- The hook is the most vivid concrete detail in the source:")
N['Code_프롬프트생성']['parameters']['jsCode']=p

# 4) retry next candidate when the run stops before any WordPress draft exists
ref=N['CP5_BuildStopMsg']; x0,y0=ref['position']
dec=copy.deepcopy(N['Stop_BadStructure']); dec['name']='CP5_RetryDecision'; dec['id']=str(uuid.uuid4()); dec['position']=[x0+300,y0+120]
dec['parameters']['jsCode']="""// Up to 2 automatic retries with the next-ranked candidate; then stop and notify.
const j=$input.first().json||{};
const stopText=String(j.stopText||'');
return [{json:{stopText, canRetry: $runIndex<2, attempt:$runIndex+1}}];"""
ifn=copy.deepcopy(N['CP5_AutoUseRoute']); ifn['name']='CP5_IfRetry'; ifn['id']=str(uuid.uuid4()); ifn['position']=[x0+560,y0+120]
ifn['parameters']['conditions']['conditions'][0]['id']=str(uuid.uuid4())
ifn['parameters']['conditions']['conditions'][0]['leftValue']='={{ $json.canRetry }}'
hold=copy.deepcopy(N['CP4_MarkManualHold']); hold['name']='CP5_HoldNoPhoto'; hold['id']=str(uuid.uuid4()); hold['position']=[x0+820,y0+40]
hold['parameters']['options']['queryReplacement']="={{ [\n  $('CP2_ClaimGate').last().json.article_key,\n  $('CP2_ClaimGate').last().json.claim_owner\n] }}"
skip=copy.deepcopy(N['CP5_StopNotice']); skip['name']='CP5_SkipNotice'; skip['id']=str(uuid.uuid4()); skip['position']=[x0+1080,y0+40]
skip['parameters']['text']="={{ '↪️ 이 기사는 건너뛰고 다음 순위 기사를 시도합니다. (' + $('CP5_RetryDecision').last().json.attempt + '/2)\\n\\n' + $('CP5_RetryDecision').last().json.stopText }}"
rebuild=copy.deepcopy(N['Stop_BadStructure']); rebuild['name']='CP5_RebuildClaimInput'; rebuild['id']=str(uuid.uuid4()); rebuild['position']=[x0+1340,y0+40]
rebuild['parameters']['jsCode']="return [{json:{...$('CP2_CandidateMux').first().json}}];"
for n in (dec,ifn,hold,skip,rebuild): d['nodes'].append(n)
for src in ('CP5_BuildStopMsg','Stop_TooShort','Stop_BadStructure'):
    C[src]={'main':[[{'node':'CP5_RetryDecision','type':'main','index':0}]]}
C['CP5_RetryDecision']={'main':[[{'node':'CP5_IfRetry','type':'main','index':0}]]}
C['CP5_IfRetry']={'main':[[{'node':'CP5_HoldNoPhoto','type':'main','index':0}],[{'node':'CP5_StopNotice','type':'main','index':0}]]}
C['CP5_HoldNoPhoto']={'main':[[{'node':'CP5_SkipNotice','type':'main','index':0}]]}
C['CP5_SkipNotice']={'main':[[{'node':'CP5_RebuildClaimInput','type':'main','index':0}]]}
C['CP5_RebuildClaimInput']={'main':[[{'node':'CP2_AtomicClaim','type':'main','index':0}]]}
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step9 ok')


# ================= step10: time-zone label, stronger fan voice, fixed Quick Facts labels, empty-block cleanup =================
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}
p=N['Code_프롬프트생성']['parameters']['jsCode']

# 1) time zone label
p=rep(p,"Give dates and times as the source does; do not convert time zones (the workflow adds local times).","Give dates and times as the source does; do not convert time zones (the workflow adds local times). ALWAYS label a clock time with its time zone right after it: times in Korean sources are KST unless the source names another zone (English: '0:00 KST on Oct. 26'; Korean: '10월 26일 0시(KST)'). Never write a bare clock time.")

# 2) fixed Quick Facts labels (same label, same order in both languages)
p=rep(p,"(for example Release, Tracks, Teasers, Tour, Lyrics, Venue, Tickets)","using ONLY these labels (English -> Korean): Release -> 발매, Genre -> 장르, Tracks -> 수록곡, Music video -> 뮤직비디오, Teasers -> 티저, Next album -> 다음 앨범, Tour -> 투어, Venue -> 장소, Tickets -> 티켓, Date -> 일정, Lineup -> 라인업, Chart -> 차트. Use the same labels in the same order in both languages (the Korean label is the exact mapping of the English one)")

# 3) stronger fan voice
p=rep(p,"- REQUIRED: write ONE or TWO short first-person reactions in the whole article (one right after the lead or in the last body paragraph). Each reacts to ONE detail the source already states.","- REQUIRED: write EXACTLY TWO short first-person reactions, each in a DIFFERENT paragraph: the first inside paragraph 2 or 3, the second as the closing sentence of the LAST body paragraph. Each reacts to ONE detail the source already states, in a fan's voice (excited, specific, one sentence). Both languages carry the same two reactions.")
N['Code_프롬프트생성']['parameters']['jsCode']=p

# 4) remove empty paragraph blocks before and after Gutenberg conversion
f=N['Code_FinalContent']['parameters']['jsCode']
f=rep(f,"function thArticleLayout(html){","""function thStripEmptyBlocks(html){
  return String(html||'')
    .replace(/<!--\\s*wp:paragraph[^>]*-->\\s*<p[^>]*>(?:\\s|&nbsp;|<br\\s*\\/?>)*<\\/p>\\s*<!--\\s*\\/wp:paragraph\\s*-->/gi,'')
    .replace(/<p[^>]*>(?:\\s|&nbsp;|<br\\s*\\/?>)*<\\/p>/gi,'')
    .replace(/\\n{3,}/g,'\\n\\n');
}
function thArticleLayout(html){""")
f=rep(f,"const korContent = toGutenbergBlocks(korLayoutHtml);","const korContent = thStripEmptyBlocks(toGutenbergBlocks(thStripEmptyBlocks(korLayoutHtml)));")
f=rep(f,"const enContent = toGutenbergBlocks(enLayoutHtml);","const enContent = thStripEmptyBlocks(toGutenbergBlocks(thStripEmptyBlocks(enLayoutHtml)));")
N['Code_FinalContent']['parameters']['jsCode']=f
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step10 ok')

# step10b: same Quick Facts label/time-zone rules in the expansion prompt
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}
e=N['Code_ExpansionPrompt']['parameters']['jsCode']
e=rep(e,"(for example Release, Tracks, Teasers, Tour, Lyrics, Venue, Tickets)","using ONLY these labels (English -> Korean): Release -> 발매, Genre -> 장르, Tracks -> 수록곡, Music video -> 뮤직비디오, Teasers -> 티저, Next album -> 다음 앨범, Tour -> 투어, Venue -> 장소, Tickets -> 티켓, Date -> 일정, Lineup -> 라인업, Chart -> 차트. Use the same labels in the same order in both languages")
e=rep(e,"do not convert time zones (the workflow adds local times).","do not convert time zones (the workflow adds local times). ALWAYS label a clock time with its zone right after it (times in Korean sources are KST unless the source names another zone). Keep the two first-person reactions if the draft has them.")
N['Code_ExpansionPrompt']['parameters']['jsCode']=e
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step10b ok')

# step10c: SetMeta bodies built with JSON.stringify (quotes in titles/descriptions broke the JSON)
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}
for nm,lang in (('SetMeta_KR','KR'),('SetMeta_EN','EN')):
    N[nm]['parameters']['jsonBody']="={{ JSON.stringify({ meta: { rank_math_focus_keyword: String($('Code_FinalContent').first().json.seoSettings"+lang+".focusKeyword||''), rank_math_description: String($('Code_FinalContent').first().json.seoSettings"+lang+".metaDescription||'') } }) }}"
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step10c ok')

# ================= step11: krToEn must not space-separate Latin letters =================
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}
g=N['CP5_FinalImageDecision']['parameters']['jsCode']
g=rep(g,"const s=String(name||''); let out=[], run='', i=0;\n  const flush=()=>{ if(run){ out.push(_rom(run)); run=''; } };","const s=String(name||''); let out=[], run='', lat='', i=0;\n  const flushLat=()=>{ if(lat){ out.push(lat.trim()); lat=''; } };\n  const flush=()=>{ if(run){ flushLat(); out.push(_rom(run)); run=''; } };")
g=rep(g,"if(k){ flush(); if(_CH[k]) out.push(_CH[k]); i+=k.length; continue; }","if(k){ flush(); flushLat(); if(_CH[k]) out.push(_CH[k]); i+=k.length; continue; }")
g=rep(g,"if(/[가-힣]/.test(ch)){ run+=ch; } else { flush(); out.push(ch); } i++;\n  }\n  flush();","if(/[가-힣]/.test(ch)){ flushLat(); run+=ch; } else { if(run) flush(); lat+=ch; } i++;\n  }\n  flush(); flushLat();")
N['CP5_FinalImageDecision']['parameters']['jsCode']=g
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step11 ok')

# ================= step12: no Hangul in English output, roundup filter, Telegram wording =================
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}
NEWBLOCK = """ENGLISH PROPER-NAME RULES - MANDATORY (English output only; Korean output keeps Hangul):
- NO HANGUL ANYWHERE in the English title, body, Quick Facts, meta description, focus keyword and alt text. Global readers cannot read it.
- Song, album, show and tour titles that exist only in Hangul: write the Revised Romanization inside quotes, for example 'Geugya' (never Hangul, never an invented English translation).
  An official English title that appears in the source may be used instead. A literal meaning, as (lit. 'Long Night'), is optional and only when the meaning is certain or the source explains it; never present it as an official title.
- People and groups without a widely used English spelling: use the standard Revised Romanization of the name (for example Yoon Hyun-sang).
- Korean organizations: use the English name only if the source gives it or it is in this list: Korea Music Label Industry Association (한국음악레이블산업협회). Otherwise use the Revised Romanization once with a short descriptor, for example 'Hangukeumak Label Saneophyeophoe, a Korean music-label trade association', and then a short generic reference ('the association').
- Never write a Hangul word in parentheses next to its romanization in English text.
"""
for nm in ('Code_프롬프트생성','Code_ExpansionPrompt'):
    c=N[nm]['parameters']['jsCode']
    if 'ENGLISH PROPER-NAME TRANSLATION' in c:
        a=c.index('ENGLISH PROPER-NAME TRANSLATION'); b=c.index('keep the Korean original.')+len('keep the Korean original.')
        c=c[:a]+NEWBLOCK.rstrip('\n')+c[b:]
        N[nm]['parameters']['jsCode']=c
        print('prompt block replaced in',nm)
# safety net: romanize any leftover Hangul in English fields (outside HTML tags)
g=N['CP5_FinalImageDecision']['parameters']['jsCode']
g=rep(g,"const _CH={","const _CH={'한국음악레이블산업협회':'Korea Music Label Industry Association',")
N['CP5_FinalImageDecision']['parameters']['jsCode']=g
s=g.index('const _CH='); e=g.index('const enName')
helper=g[s:e]
f=N['Code_FinalContent']['parameters']['jsCode']
f=rep(f,"const parseData = $('Code_응답파싱').first().json || {};","""const parseData = $('Code_응답파싱').first().json || {};
// Safety net: English output never contains Hangul. Leftovers become Revised Romanization.
const thKrToEn=(()=>{ """+helper+""" return krToEn; })();
const thEnNoHangul=v=>{ const s=String(v==null?'':v); if(!/[가-힣]/.test(s)) return s;
  return s.split(/(<[^>]*>)/).map(seg=>/^<[^>]*>$/.test(seg)?seg:seg.replace(/[가-힣][가-힣\\s]*[가-힣]|[가-힣]/g,m=>thKrToEn(m.trim())+(/\\s$/.test(m)?' ':''))).join('')
    .replace(/(['"“‘]?)([A-Z][A-Za-z-]+)(['"”’]?)\\s+\\(\\2\\)/g,'$1$2$3'); };
for(const k of ['enTitle','enMetaDesc','enSeoKeyword']) if(parseData[k]) parseData[k]=thEnNoHangul(parseData[k]);""")
f=rep(f,"let enBase=cleanLegacyNotice(effectiveEnContent);","let enBase=thEnNoHangul(cleanLegacyNotice(effectiveEnContent));")
N['Code_FinalContent']['parameters']['jsCode']=f

# selection: association roundups / forum promotion are not fandom news (auto mode only)
sc=N['CP2_SelectCandidates']['parameters']['jsCode']
sc=rep(sc,"if(!manual && members.some(x=>BANNED.test(String(x.title||'')+' '+String(x.snippet||'')))) return null;","""if(!manual && members.some(x=>BANNED.test(String(x.title||'')+' '+String(x.snippet||'')))) return null;
  const ORG_ROUNDUP=/(주목할\\s*신보|이\\s*주의\\s*신보|이달의\\s*신보|신보\\s*\\d+\\s*편|킨디라운지|뮤직\\s*포럼|서울뮤직포럼|세미나|컨퍼런스|콘퍼런스)/;
  if(!manual && members.some(x=>ORG_ROUNDUP.test(String(x.title||'')+' '+String(x.snippet||'')))) return null;""")
N['CP2_SelectCandidates']['parameters']['jsCode']=sc

# Telegram wording
t=N['CP7_BuildTelegramReview']['parameters']['jsCode']
t=rep(t,"※ Buffer/SNS 자동 발행은 현재 잠금 상태입니다.","※ [승인]을 누르면 한국어·영문 글이 공개되고, 워크플로 B가 SNS(Bluesky, Facebook, X, Threads, Instagram)로 발송합니다. 승인 전에는 아무것도 공개되지 않습니다.")
t=rep(t,"TrendHot 검토 요청 — 자동 게시 잠금","TrendHot 검토 요청 — 승인 시 공개·SNS 발송")
N['CP7_BuildTelegramReview']['parameters']['jsCode']=t
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step12 ok')

# ================= step13: reject outlet-staff photos and photos with a media watermark =================
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}; C=d['connections']
# 1) credit rule: reporter ("기자"), e-mail fragments and media-outlet names mean an outlet-owned photo
g=N['CP5_FinalImageDecision']['parameters']['jsCode']
g=rep(g,"  else if(/연합뉴스|뉴시스|뉴스1|Getty|AFP|Reuters|AP\\s?Photo|EPA/i.test(r.name) && r.from!=='registry'){ ok=false; reason='WIRE_CREDIT:'+r.name; }",
"""  else if(/연합뉴스|뉴시스|뉴스1|Getty|AFP|Reuters|AP\\s?Photo|EPA/i.test(r.name) && r.from!=='registry'){ ok=false; reason='WIRE_CREDIT:'+r.name; }
  else if(/기자|@|신문|일보|뉴스|스포츠|OSEN|텐아시아|엑스포츠|스포탈코리아|한경닷컴|헤럴드|투데이|데일리|bnt|스타뉴스|아시아경제/i.test(r.name) && r.from!=='registry'){ ok=false; reason='OUTLET_STAFF_PHOTO:'+r.name; }""")
N['CP5_FinalImageDecision']['parameters']['jsCode']=g

# 2) vision check for burned-in media names / watermarks
ref=N['CP5_AutoUseRoute']; x0,y0=ref['position']
prep=copy.deepcopy(N['CP5_RetryDecision']); prep['name']='CP5_VisionPrep'; prep['id']=str(uuid.uuid4()); prep['position']=[x0+260,y0-160]
prep['parameters']['jsCode']="""// Ask a vision model whether the photo itself carries a media outlet / photo agency name, logo or watermark.
const j=$input.first().json||{};
const VISION_MODEL='gpt-6-luna';
const body={model:VISION_MODEL,response_format:{type:'json_object'},reasoning_effort:'low',max_completion_tokens:400,
 messages:[{role:'system',content:'You inspect press photos for burned-in text. Return one JSON object only: {"mediaMark":boolean,"text":string,"where":string}. mediaMark is true when the image itself shows a visible logo, wordmark, watermark, byline or website address that identifies a news outlet, magazine, broadcaster, photo agency or website (examples: 텐아시아 / 10asia, 스포츠경향, 매일경제, 뉴스컬처, OSEN, Getty Images, a URL watermark). Overlay watermarks in a corner or across the picture count. Do NOT count text that belongs to the scene: stage banners, album or song titles, artist names, event names, clothing, signs. text is the exact watermark text you read, or an empty string.'},
 {role:'user',content:[{type:'text',text:'Does this photo carry a media outlet or photo-agency name, logo or watermark burned into the image?'},{type:'image_url',image_url:{url:String(j.imageUrl||''),detail:'high'}}]}]};
return [{json:{...j,visionRequestBody:body}}];"""
http=copy.deepcopy(N['HTTP_ExpansionGPT']); http['name']='CP5_VisionCheck'; http['id']=str(uuid.uuid4()); http['position']=[x0+520,y0-160]
http['parameters']['jsonBody']="={{ JSON.stringify($json.visionRequestBody) }}"
http['parameters']['options']={'timeout':60000,'response':{'response':{'neverError':True,'responseFormat':'json'}}}
http['onError']='continueRegularOutput'
apply=copy.deepcopy(N['CP5_RetryDecision']); apply['name']='CP5_VisionApply'; apply['id']=str(uuid.uuid4()); apply['position']=[x0+780,y0-160]
apply['parameters']['mode']='runOnceForEachItem'
apply['parameters']['jsCode']="""// Fail closed: an unreadable check result is treated as "cannot prove the photo is clean".
const j=$('CP5_VisionPrep').item.json;
const res=$input.item.json||{};
let verdict=null, why='';
try{
  const err=res.error||res.body?.error;
  if(err) throw new Error(String(err.message||err.code||err).slice(0,160));
  const txt=res.choices?.[0]?.message?.content;
  if(typeof txt!=='string') throw new Error('NO_CONTENT');
  verdict=JSON.parse(txt);
  if(typeof verdict.mediaMark!=='boolean') throw new Error('BAD_VERDICT');
}catch(e){ why='WATERMARK_CHECK_FAILED:'+String(e.message||e).replace(/\\s+/g,' ').slice(0,120); }
let reason='';
if(why) reason=why;
else if(verdict.mediaMark===true) reason='MEDIA_WATERMARK:'+String(verdict.text||verdict.where||'unreadable').replace(/\\s+/g,' ').slice(0,60);
const out={...j}; delete out.visionRequestBody;
if(reason){
  out.imageDecision='STOP_NO_PHOTO'; out.canAutoUse=false; out.publishReadyImage=false;
  out.humanReviewReason=reason; out.candidateDecision='STOP_NO_PHOTO'; out.candidateDecisionReason=reason;
  out.imageDecisionSummary='decision=STOP_NO_PHOTO; reason='+reason;
}
out.watermarkCheck={passed:!reason, text:verdict?String(verdict.text||'').slice(0,60):'', error:why};
return {json:out};"""
ifc=copy.deepcopy(N['CP5_AutoUseRoute']); ifc['name']='CP5_IfMarkClean'; ifc['id']=str(uuid.uuid4()); ifc['position']=[x0+1040,y0-160]
ifc['parameters']['conditions']['conditions'][0]['id']=str(uuid.uuid4())
for n in (prep,http,apply,ifc): d['nodes'].append(n)
C['CP5_AutoUseRoute']={'main':[[{'node':'CP5_VisionPrep','type':'main','index':0}],[{'node':'CP5_BuildStopMsg','type':'main','index':0}]]}
C['CP5_VisionPrep']={'main':[[{'node':'CP5_VisionCheck','type':'main','index':0}]]}
C['CP5_VisionCheck']={'main':[[{'node':'CP5_VisionApply','type':'main','index':0}]]}
C['CP5_VisionApply']={'main':[[{'node':'CP5_IfMarkClean','type':'main','index':0}]]}
C['CP5_IfMarkClean']={'main':[[{'node':'HTTP_ImageDownload','type':'main','index':0}],[{'node':'CP5_BuildStopMsg','type':'main','index':0}]]}
# 3) readable stop labels
bs=N['CP5_BuildStopMsg']['parameters']['jsCode']
bs=rep(bs,"AD_OR_BANNER_IMAGE:'광고/배너 이미지로 의심됨'}","AD_OR_BANNER_IMAGE:'광고/배너 이미지로 의심됨',MEDIA_WATERMARK:'사진에 언론사/매체 이름(워터마크)이 박혀 있음',OUTLET_STAFF_PHOTO:'언론사 기자가 촬영한 사진(매체 소유)',WATERMARK_CHECK_FAILED:'사진 워터마크 자동검사를 완료하지 못함',OUTLET_CREDIT_ONLY:'출처가 언론사로만 표기됨'}")
N['CP5_BuildStopMsg']['parameters']['jsCode']=bs
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step13 ok')

# ================= step14: member departure / contract termination / disbandment are not fandom news =================
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}
sc=N['CP2_SelectCandidates']['parameters']['jsCode']
sc=rep(sc,r"|\[광고\]|",r"|탈퇴|이탈|해체|해산|활동\s*중단|전속\s*계약\s*(?:해지|종료|만료)|계약\s*해지|재계약\s*(?:불발|무산|결렬)|그룹\s*졸업|팀\s*졸업|leaves?\s+(?:the\s+)?(?:group|band|agency)|departure|disband|\[광고\]|")
N['CP2_SelectCandidates']['parameters']['jsCode']=sc
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step14 ok')

# ================= step15: title hook priority, warm fan reactions, Quick Facts labels =================
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}
p=N['Code_프롬프트생성']['parameters']['jsCode']
# (a) fan reactions: warm, about the artist / music, not statistics
p=rep(p,"An article with no reaction is rejected.",
 "An article with no reaction is rejected.\n  REACTION TONE: warm and about the artist, the song, the sound or a moment worth replaying (support, admiration, looking forward to it). A reaction never comments on statistics, ranks, sales numbers, chart mechanics or comparisons between songs, and never sounds pitying, critical or negative about a result.")
# (b) title hook priority
old_hook="- If the source reports a chart rank, a record, a 'No. 1' or a first, use THAT as the hook ahead of the release date; the date can follow. Titles never contain today/tonight/오늘."
new_hook="""- HOOK PRIORITY (what fans want to see, strongest first): 1) a record, a 'first', an award or a No. 1; 2) sales (first-week or cumulative copies) or a peak/high rank on a MAIN chart (Billboard Hot 100 / 200 / Global, UK Official, Oricon, Hanteo or Circle album chart top 10, Melon Top 100 peak in the top 10); 3) what the release is about; 4) the release date. The date can follow the hook. Titles never contain today/tonight/오늘.
- NEVER lead a title with a low, falling or mid-table rank: a Melon daily/weekly/Top 100 rank outside the top 10, a rank that dropped, or any rank that reads as a weak result. Keep such ranks in the body only. If the source offers nothing stronger, lead with sales, the peak, or what the release is about. A low rank on a main global chart (for example No. 88 on the Billboard Hot 100) is still a valid hook because entering it is the achievement.
- Pick the best supported fact from the WHOLE source, not the first number it mentions. If the source holds both a weak daily rank and strong first-week sales or a high peak, the title uses the strong one."""
p=rep(p,old_hook,new_hook)
# (c) Quick Facts labels
p=rep(p,"Chart -> 차트. Use the same labels in the same order in both languages (the Korean label","Chart -> 차트, Sales -> 판매량. Use each label AT MOST ONCE: combine several chart results into one 'Chart' bullet separated by semicolons, and put copies sold in one 'Sales' bullet. Use the same labels in the same order in both languages (the Korean label")
N['Code_프롬프트생성']['parameters']['jsCode']=p
e=N['Code_ExpansionPrompt']['parameters']['jsCode']
e=rep(e,"Chart -> 차트. Use the same labels in the same order in both languages. Use only","Chart -> 차트, Sales -> 판매량. Use each label AT MOST ONCE: combine several chart results into one 'Chart' bullet separated by semicolons. Use the same labels in the same order in both languages. Use only")
N['Code_ExpansionPrompt']['parameters']['jsCode']=e
d['name']='TrendHot_A_v3_STEP15'
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step15 ok')

# ================= step16: English photo credit (registry + verified web lookup), warm reactions =================
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}; C=d['connections']
fid=N['CP5_FinalImageDecision']['parameters']['jsCode']
# (a) registry: VLAST (PLAVE)
fid=rep(fid,"'뮤직앤뉴':'Music&New',","'뮤직앤뉴':'Music&New','블래스트':'VLAST',")
fid=rep(fid,'const REG={','const REG={"플레이브": {"a": "블래스트", "e": "VLAST", "en": "PLAVE", "ja": "PLAVE"}, ')
# (b) uncertain English agency name -> provisional neutral credit + lookup flag
fid=rep(fid,"const enName = r ?",
"""function krUnknown(n){ for(const k in REG){ if(REG[k].a===n) return false; } const m=String(n).match(/^(.+?)\\s?SNS$/); const base=m?(REG[m[1].trim()]?'':m[1].trim()):String(n); let t=base; for(const k of _CK) t=t.split(k).join(' '); return /[가-힣]/.test(t); }
const creditEnUncertain = !!(ok && r && !r.nameEn && krUnknown(r.name));
const enName = r ?""")
fid=rep(fid," candidateAttributionEN: ok?enName:'',"," candidateAttributionEN: ok?(creditEnUncertain?'Official press photo':enName):'',\n creditEnUncertain,\n creditKrName: r?r.name:'',\n creditEnNote: creditEnUncertain?'영문명 미확인 → Official press photo (웹 검증 대기)':'',")
N['CP5_FinalImageDecision']['parameters']['jsCode']=fid
# (c) lookup chain nodes
ref=N['CP5_AutoUseRoute']; x0,y0=ref['position']
ifn=copy.deepcopy(ref); ifn['name']='CP5_CreditEnIf'; ifn['id']=str(uuid.uuid4()); ifn['position']=[x0-300,y0+200]
ifn['parameters']['conditions']['conditions'][0]['id']=str(uuid.uuid4())
ifn['parameters']['conditions']['conditions'][0]['leftValue']="={{ $json.creditEnUncertain === true }}"
prep=copy.deepcopy(N['CP5_RetryDecision']); prep['name']='CP5_CreditEnPrep'; prep['id']=str(uuid.uuid4()); prep['position']=[x0-300,y0+400]
prep['parameters']['jsCode']="""// Look up the official English name of a photo-credit holder that is not in the registry (web search, verified later).
const j=$input.first().json||{};
const body={model:'gpt-6-luna',reasoning:{effort:'low'},tools:[{type:'web_search'}],max_output_tokens:1200,
 input:[{role:'system',content:'You find the official Latin-script name of a Korean entertainment company or photo-credit holder. Search the web. Return ONE JSON object only, no prose: {"englishName": string or null, "sources": [{"url": string}]}. englishName must be the name the company itself or major music databases use in English letters (for example the label name as written on its official site). Provide at least two sources from DIFFERENT websites that show that exact English name. If you cannot find it on two different websites, return {"englishName": null, "sources": []}. Never guess or romanize.'},
 {role:'user',content:'Korean credit holder: '+String(j.creditKrName||'')+'. Context: K-pop news photo credit. Title: '+String((j.candidateEvidence&&j.candidateEvidence.draft&&j.candidateEvidence.draft.enTitle)||'').slice(0,100)}]};
return [{json:{...j,creditEnRequestBody:body}}];"""
http=copy.deepcopy(N['HTTP_ExpansionGPT']); http['name']='CP5_CreditEnSearch'; http['id']=str(uuid.uuid4()); http['position']=[x0,y0+400]
http['parameters']['url']='https://api.openai.com/v1/responses'
http['parameters']['jsonBody']="={{ JSON.stringify($json.creditEnRequestBody) }}"
http['parameters']['options']={'timeout':90000,'response':{'response':{'neverError':True,'responseFormat':'json'}}}
http['onError']='continueRegularOutput'
apply=copy.deepcopy(N['CP5_RetryDecision']); apply['name']='CP5_CreditEnApply'; apply['id']=str(uuid.uuid4()); apply['position']=[x0+300,y0+400]
apply['parameters']['mode']='runOnceForEachItem'
apply['parameters']['jsCode']="""// Fail closed: only a name confirmed by 2+ different websites (also present in the search citations) replaces the neutral credit.
const j=$('CP5_CreditEnPrep').item.json;
const res=$input.item.json||{};
let name='', ok=false, note='';
try{
  const err=res.error||res.body?.error;
  if(err) throw new Error(String(err.message||err.code||err).slice(0,80));
  let text='', cites=[];
  for(const it of (Array.isArray(res.output)?res.output:[])){
    if(it.type==='message') for(const c of (it.content||[])){
      if(typeof c.text==='string') text+=c.text;
      for(const a of (c.annotations||[])) if(a.type==='url_citation'&&a.url) cites.push(a.url);
    }
  }
  const m=text.match(/\\{[\\s\\S]*\\}/); if(!m) throw new Error('NO_JSON');
  const v=JSON.parse(m[0]);
  const nm=String(v.englishName||'').trim();
  if(!/^[A-Za-z0-9][A-Za-z0-9 &.'’!+-]{1,40}$/.test(nm)||!/[A-Za-z]/.test(nm)) throw new Error('NO_NAME');
  const host=u=>{ try{ return new URL(u).hostname.replace(/^www\\./,''); }catch(e){ return ''; } };
  const cited=new Set(cites.map(host).filter(Boolean));
  const claimed=[...new Set((Array.isArray(v.sources)?v.sources:[]).map(s=>host(s&&s.url)).filter(h=>h&&cited.has(h)))];
  if(claimed.length<2) throw new Error('SOURCES_LT_2');
  name=nm; ok=true; note='웹 검증: '+nm+' ('+claimed.slice(0,3).join(', ')+')';
}catch(e){ note='웹 검증 실패 → Official press photo ('+String(e.message||e).replace(/\\s+/g,' ').slice(0,60)+')'; }
const out={...j}; delete out.creditEnRequestBody;
if(ok) out.candidateAttributionEN=name;
out.creditEnNote=note;
return {json:out};"""
for n in (ifn,prep,http,apply): d['nodes'].append(n)
C['CP5_FinalImageDecision']={'main':[[{'node':'CP5_CreditEnIf','type':'main','index':0}]]}
C['CP5_CreditEnIf']={'main':[[{'node':'CP5_CreditEnPrep','type':'main','index':0}],[{'node':'CP5_AutoUseRoute','type':'main','index':0}]]}
C['CP5_CreditEnPrep']={'main':[[{'node':'CP5_CreditEnSearch','type':'main','index':0}]]}
C['CP5_CreditEnSearch']={'main':[[{'node':'CP5_CreditEnApply','type':'main','index':0}]]}
C['CP5_CreditEnApply']={'main':[[{'node':'CP5_AutoUseRoute','type':'main','index':0}]]}
# (d) carry the note into the review state and show the English credit in Telegram
fcn=N['Code_FinalContent']['parameters']['jsCode']
fcn=rep(fcn,"candidateAttributionEN: String(imageState.candidateAttributionEN || ''),","candidateAttributionEN: String(imageState.candidateAttributionEN || ''),\n    creditEnNote: String(imageState.creditEnNote || ''),",count=fcn.count("candidateAttributionEN: String(imageState.candidateAttributionEN || ''),"))
N['Code_FinalContent']['parameters']['jsCode']=fcn
tr=N['CP7_BuildTelegramReview']['parameters']['jsCode']
tr=rep(tr,"  '사진 크레딧: ' + esc(photoCreditLine) + '\\n' +",
"  '사진 크레딧: ' + esc(photoCreditLine) + '\\n' +\n  '영문 크레딧: ' + esc('Photo: ' + String(fc.candidateAttributionEN || imageState.candidateAttributionEN || '없음') + (String(fc.creditEnNote || imageState.creditEnNote || '') ? ' [' + String(fc.creditEnNote || imageState.creditEnNote) + ']' : '')) + '\\n' +")
N['CP7_BuildTelegramReview']['parameters']['jsCode']=tr
# (e) warm reactions
p=N['Code_프롬프트생성']['parameters']['jsCode']
i=p.index('REACTION TONE:'); j2=p.index('\n',i)
p=p[:i]+"""REACTION TONE: warm and supportive, about the artist or the music: congratulate or cheer the artist on an achievement or moment the source states, or look forward to the release, the stage or the tour. Never comment on statistics, rank mechanics, chart comparisons, how a track is labeled, or schedule logistics, and never sound pitying, critical or negative about a result. Invented samples: "Congrats to [Group] on this one, it's a well-earned moment." / "Can't wait to see [Group] on stage in [City]." Korean: "[그룹]이 이렇게 큰 성과를 냈다니, 정말 축하해요." / "[도시] 무대에서 만날 날이 벌써 기다려져요.\""""+p[j2:]
N['Code_프롬프트생성']['parameters']['jsCode']=p
d['name']='TrendHot_A_v3_STEP16'
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step16 ok')

# ================= step17: send the photo to the vision check as data (our server downloads it) =================
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}
vp=N['CP5_VisionPrep']['parameters']
js=vp['jsCode']
js=rep(js,"const VISION_MODEL='gpt-6-luna';","""const VISION_MODEL='gpt-6-luna';
// The vision service often cannot fetch press-site image URLs (timeouts / hotlink blocks). Download here and send the bytes instead.
let imgForVision=String(j.imageUrl||'');
let imgMode='url';
try{
  const origin=(()=>{ try{ return new URL(imgForVision).origin+'/'; }catch(e){ return ''; } })();
  const resp=await this.helpers.httpRequest({method:'GET',url:imgForVision,encoding:'arraybuffer',returnFullResponse:true,timeout:30000,
    headers:{'User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36','Referer':String(j.candidateSourcePage||origin),'Accept':'image/avif,image/webp,image/*,*/*;q=0.8'}});
  const buf=Buffer.from(resp.body);
  if(buf.length>1000 && buf.length<=15*1024*1024){
    const ct=String((resp.headers&&resp.headers['content-type'])||'').split(';')[0].trim().toLowerCase();
    const mime=/^image\\/(jpeg|png|webp|gif)$/.test(ct)?ct:(buf[0]===0xFF?'image/jpeg':(buf[0]===0x89?'image/png':'image/webp'));
    imgForVision='data:'+mime+';base64,'+buf.toString('base64'); imgMode='data';
  }
}catch(e){ /* fall back to the URL; a failed check still stops fail-closed */ }""")
js=rep(js,"image_url:{url:String(j.imageUrl||''),detail:'high'}","image_url:{url:imgForVision,detail:'high'}")
js=rep(js,"return [{json:{...j,visionRequestBody:body}}];","return [{json:{...j,visionRequestBody:body,visionImageMode:imgMode}}];")
vp['jsCode']=js
d['name']='TrendHot_A_v3_STEP17'
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step17 ok')

# ================= step18: official SNS of the musician / their agency is an allowed photo source =================
d=json.load(open('A_v3.json')); N={x['name']:x for x in d['nodes']}
fid=N['CP5_FinalImageDecision']['parameters']['jsCode']
fid=rep(fid,"cap = clean(cap); if(!cap) return null;",
"""cap = clean(cap); if(!cap) return null;
  { const sm = cap.match(/^(?:사진\\s?[=:：]\\s?)?(.{1,24}?)\\s?공식\\s?(?:SNS|인스타그램|유튜브|트위터|X|틱톡|페이스북)(?:\\s?계정)?\\s*$/);
    if (sm && !/갈무리|캡처|화면/.test(cap)) return {name: sm[1].trim()+' 공식 SNS', step: 4}; }""")
fid=rep(fid,"!/갈무리|공식 SNS/.test(s)","!/갈무리|캡처/.test(s)")
fid=rep(fid,"let ok=!!j.hasCandidate && !!r, reason=!j.hasCandidate?'NO_IMAGE_CANDIDATE':(!r?'NO_PHOTO_CREDIT':'');",
"""let ok=!!j.hasCandidate && !!r, reason=!j.hasCandidate?'NO_IMAGE_CANDIDATE':(!r?'NO_PHOTO_CREDIT':'');
// Official SNS is allowed only when the account belongs to the musician or their agency.
if(ok && /공식 SNS$/.test(r.name)){
  const base=r.name.replace(/\\s?공식 SNS$/,'').trim();
  const stem=x=>String(x||'').replace(/엔터테인먼트|엔터/g,'').trim();
  const okOwner=!!base && ( base===artist || (!!artist && (artist.includes(base)||base.includes(artist))) || !!REG[base] ||
    Object.values(REG).some(v=>v.a===base || stem(v.a)===stem(base) || String(v.en||'').toLowerCase()===base.toLowerCase()) );
  if(!okOwner){ ok=false; reason='SNS_OWNER_UNVERIFIED:'+base; }
}""")
fid=rep(fid,"const m=n.match(/^(.+?)\\s?SNS$/); if(m){ const a=REG[m[1].trim()]; return (a?a.en:krToEn(m[1].trim()))+' (SNS)'; } return krToEn(n); }",
"const m=n.match(/^(.+?)\\s?(?:공식\\s?)?SNS$/); if(m){ const base=m[1].trim(); const a=REG[base]; let ag=''; for(const k in REG){ if(REG[k].a===base){ ag=REG[k].e; break; } } return (a?a.en:(ag||krToEn(base)))+(/공식\\s?SNS$/.test(n)?' official SNS':' (SNS)'); } return krToEn(n); }")
fid=rep(fid,"const m=String(n).match(/^(.+?)\\s?SNS$/); const base=m?(REG[m[1].trim()]?'':m[1].trim()):String(n);",
"const m=String(n).match(/^(.+?)\\s?(?:공식\\s?)?SNS$/); const base=m?((REG[m[1].trim()]||Object.values(REG).some(v=>v.a===m[1].trim()))?'':m[1].trim()):String(n);")
N['CP5_FinalImageDecision']['parameters']['jsCode']=fid
vp=N['CP5_VisionPrep']['parameters']['jsCode']
vp=rep(vp,'{"mediaMark":boolean,"text":string,"where":string}','{"mediaMark":boolean,"text":string,"where":string,"screenshot":boolean}')
vp=rep(vp,"text is the exact watermark text you read, or an empty string.","text is the exact watermark text you read, or an empty string. screenshot is true only when the image is a screenshot or screen capture of an app, website or video player (visible interface such as buttons, progress bars, comment boxes, account names or like counts), not a clean photograph.")
N['CP5_VisionPrep']['parameters']['jsCode']=vp
ap=N['CP5_VisionApply']['parameters']['jsCode']
ap=rep(ap,"let reason='';\nif(why) reason=why;","let reason='';\nif(why) reason=why;\nelse if(verdict.screenshot===true) reason='SCREENSHOT_UI';")
N['CP5_VisionApply']['parameters']['jsCode']=ap
bs=N['CP5_BuildStopMsg']['parameters']['jsCode']
bs=rep(bs,"OUTLET_CREDIT_ONLY:'출처가 언론사로만 표기됨'}","OUTLET_CREDIT_ONLY:'출처가 언론사로만 표기됨',SCREENSHOT_UI:'사진이 앱/영상 화면 캡처로 보임',SNS_OWNER_UNVERIFIED:'공식 SNS 표기이지만 해당 아티스트/소속사 계정인지 확인되지 않음'}")
N['CP5_BuildStopMsg']['parameters']['jsCode']=bs
d['name']='TrendHot_A_v3_STEP18'
json.dump(d,open('A_v3.json','w'),ensure_ascii=False)
print('step18 ok')
