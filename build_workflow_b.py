#!/usr/bin/env python3
"""
build_workflow_b.py - Workflow B 빌드 스크립트 (SNS 배포 및 발행)

[개요]
n8n Workflow B의 JSON을 수정하는 빌드 스크립트.
Telegram 승인 후 WordPress에 기사를 발행하고 6개 SNS 플랫폼에
최적화된 콘텐츠를 자동 배포합니다.

[주요 기능]
1. ValidateSNS 노드 패치: 앨범명 검증 실패 시 해시태그만 제거 (전체 중단 방지)
2. 카드뉴스 텍스트 길이 하한 완화 (짧은 뉴스에도 대응)
3. Code_PollAndParse 별칭 처리 (워크플로우 재개 시 호환성)
4. SNS별 콘텐츠 최적화:
   - X(Twitter): 일본어, 280자 제한
   - Instagram: 영어 카드뉴스 3-5장
   - Threads: 영어 짧은 포스트
   - Facebook: 영어 중간 길이
   - Bluesky: 영어 300자 제한

[입력] 기본 Workflow B JSON
[출력] 패치 완료된 Workflow B JSON
"""
import json,copy,re,uuid

# 입력/출력 파일 경로
SRC='/home/claude/32_TrendHot_B_FINAL_20261028.json'
OUT='/home/claude/39_TrendHot_B_B3g_resume.json'

# 워크플로우 로드 및 노드/연결 맵 구성
d=json.load(open(SRC))
N={n['name']:n for n in d['nodes']}
C=d['connections']
def rep(s,old,new,cnt=1):
    assert s.count(old)==cnt,(old[:60],s.count(old))
    return s.replace(old,new)

# 1) ValidateSNS: unverifiable album hashtag -> skip tag only
v=N['Code_ValidateSNS']['parameters']
old="if (e.albumStatus === 'named_in_final_post') tags.push(tag(e.albumEnglish, e.albumEvidence, 'album'));"
new="""if (e.albumStatus === 'named_in_final_post') {
  try { tags.push(tag(e.albumEnglish, e.albumEvidence, 'album')); }
  catch (err) {
    // Unverifiable album name: drop only the album hashtag; every other fact check stays strict.
    if (!/EVIDENCE_NOT_IN_FINAL_POST|EVIDENCE_LENGTH|ENGLISH_ENTITY_UNSUPPORTED|INVALID_ENTITY_TAG/.test(String(err && err.message))) throw err;
    e.albumStatus = 'english_name_unverified'; e.albumEnglish = ''; e.albumEvidence = '';
  }
}"""
v['jsCode']=rep(v['jsCode'],old,new)


old2="if(!name||(!inSource&&!alias)) throw new Error('SNS_TAG_ALIAS_UNVERIFIED');"
v['jsCode']=rep(v['jsCode'],old2,"if(!name||(!inSource&&!alias)) continue; // unverified extra hashtag candidate: skip it, never fail the whole post")


# card text: relax only the LOWER bounds (layout is protected by the unchanged upper bounds)
for o,n in [("range(card.coverTitleKo, 12, 42,","range(card.coverTitleKo, 8, 42,"),("range(card.coverTitleEn, 20, 80,","range(card.coverTitleEn, 12, 80,"),
            ("6, 30, w + '-headline-ko')","4, 30, w + '-headline-ko')"),("range(p.bodyKo, 60, 170,","range(p.bodyKo, 30, 170,"),("range(p.summaryEn, 60, 220,","range(p.summaryEn, 30, 220,")]:
    v['jsCode']=rep(v['jsCode'],o,n)

# 2) alias for Code_PollAndParse in SNS-stage nodes
PP="$('Code_PollAndParse')"
ALIAS="$((()=>{try{$('Code_PollAndParse').first();return 'Code_PollAndParse'}catch(e){return 'Code_B_ResumeConfig'}})())"
def alias_node(name):
    p=N[name]['parameters']
    s=json.dumps(p,ensure_ascii=False)
    assert PP in s,name
    # operate on raw string values to avoid double-escape issues
    rep_to = "$('Code_FinalPostContext')" if name.startswith('Postgres') else ALIAS
    def walk(o):
        if isinstance(o,str): return o.replace(PP,rep_to)
        if isinstance(o,list): return [walk(x) for x in o]
        if isinstance(o,dict): return {k:walk(x) for k,x in o.items()}
        return o
    N[name]['parameters']=walk(p)
for nm in ['Postgres_B_SaveSNS','Postgres_B_IntentBuffer2','Postgres_B_SaveBuffer2','Postgres_B_IntentBuffer1','Postgres_B_SaveBuffer1','Postgres_MarkApproved','Code_B_FailureContext','Code_B_ReviewNotify']:
    alias_node(nm)

# 3) FinalPostContext: fall back to the resume reads
f=N['Code_FinalPostContext']['parameters']
old="""const approval = $('Code_CheckApprovalData').first(0, 0).json;
const kr = $('HTTP_PublishKR').first(0, 0).json;
const en = $('HTTP_PublishEN').first(0, 0).json;"""
new="""let approval, kr, en, aliasesSrc, jobKeyOut, updateIdOut;
let resumed = false;
try { $('Code_B_ResumeConfig').first(0, 0); resumed = true; } catch (e) {}
if (resumed) {
  const R = $('Code_B_ResumeConfig').first(0, 0).json;
  approval = { approvalAcquired: true, approvalId: R.jobKey, krPostId: R.krPostId, enPostId: R.enPostId };
  kr = $('HTTP_ResumeReadKR').first(0, 0).json;
  en = $('HTTP_ResumeReadEN').first(0, 0).json;
  aliasesSrc = R.verifiedNameAliases || [];
  jobKeyOut = R.jobKey; updateIdOut = R.updateId;
} else {
  approval = $('Code_CheckApprovalData').first(0, 0).json;
  kr = $('HTTP_PublishKR').first(0, 0).json;
  en = $('HTTP_PublishEN').first(0, 0).json;
  aliasesSrc = $('Code_B_RuntimeConfig').first(0, 0).json.verifiedNameAliases || [];
  const PP0 = $('Code_PollAndParse').first(0, 0).json; jobKeyOut = PP0.jobKey; updateIdOut = PP0.updateId;
}"""
js=rep(f['jsCode'],old,new)
js=rep(js,"return [{ json: { approvalId: approval.approvalId, approvalAcquired: true,","return [{ json: { jobKey: jobKeyOut, updateId: updateIdOut, approvalId: approval.approvalId, approvalAcquired: true,")
js=rep(js,"verifiedNameAliases:$('Code_B_RuntimeConfig').first(0, 0).json.verifiedNameAliases||[]","verifiedNameAliases:aliasesSrc")
f['jsCode']=js

# 4) new nodes
rc=N['Code_B_RuntimeConfig']['parameters']['jsCode']
alias_block=rc.split('return [{json')[0]
resume_cfg=alias_block+"""// Resume ONLY the SNS stage of an already published WordPress pair. No publishing, no approval.
const RESUME = { jobKey:'2072:2074', updateId:'710664477', krPostId:'2072', enPostId:'2074' };
return [{json:{ ...RESUME, callbackAuthorized:true, approvalAcquired:true, route:'resume', verifiedNameAliases }}];
"""
def base(name,typ,ver,pos,params,extra=None):
    n={'id':str(uuid.uuid4()),'name':name,'type':typ,'typeVersion':ver,'position':pos,'parameters':params}
    if extra: n.update(extra)
    d['nodes'].append(n); N[name]=n; return n
X,Y=-2000,1440
base('Code_B_ResumeConfig','n8n-nodes-base.code',2,[X+300,Y],{'jsCode':resume_cfg})
reopen_sql="""-- $1 job key, $2 new owner (this execution), $3 Telegram update id.
-- Re-open ONLY a job that is needs_review, has exactly the 2 confirmed WordPress receipts, and has no SNS saved and no other step.
WITH job AS MATERIALIZED (
 SELECT * FROM trendhot_v3.dispatch_jobs WHERE job_key=$1::text AND state='needs_review' AND sns_payload IS NULL FOR UPDATE
), ok AS (
 SELECT j.job_key FROM job j
 WHERE (SELECT count(*) FROM trendhot_v3.dispatch_steps s WHERE s.job_key=j.job_key)=2
   AND (SELECT count(*) FROM trendhot_v3.dispatch_steps s WHERE s.job_key=j.job_key AND s.step_key IN('wp_kr','wp_en') AND s.state='confirmed')=2
   AND EXISTS(SELECT 1 FROM public.pending_approvals p WHERE p.kr_post_id=j.kr_post_id AND p.en_post_id=j.en_post_id AND p.status='processing')
), jr AS (
 UPDATE trendhot_v3.dispatch_jobs j SET state='processing',owner=$2::text,lease_until=now()+interval '45 minutes',last_error=NULL,updated_at=now()
 FROM ok WHERE j.job_key=ok.job_key RETURNING j.job_key
), ur AS (
 UPDATE trendhot_v3.telegram_updates u SET state='processing',claim_owner=$2::text,lease_until=now()+interval '45 minutes',error_message=NULL,updated_at=now()
 FROM jr WHERE u.bot_key='trendhot_main' AND u.update_id=$3::bigint AND u.state='needs_review' RETURNING u.update_id
)
SELECT EXISTS(SELECT 1 FROM jr) AND EXISTS(SELECT 1 FROM ur) AS reopened;
"""
cj=N['Postgres_B_CreateJob']
base('Postgres_B_ResumeReopen','n8n-nodes-base.postgres',2.6,[X+600,Y],
 {'operation':'executeQuery','query':reopen_sql,'options':{'queryBatching':'single','queryReplacement':"={{ [$('Code_B_ResumeConfig').first().json.jobKey,String($execution.id),$('Code_B_ResumeConfig').first().json.updateId] }}"}},
 {'retryOnFail':False,'credentials':cj['credentials'],'onError':'continueErrorOutput'})
ifc=copy.deepcopy(N['IF_B_Callback']['parameters'])
ifc['conditions']['conditions'][0]['id']='IF_B_Reopened'
ifc['conditions']['conditions'][0]['leftValue']="={{ $json.reopened === true }}"
base('IF_B_Reopened','n8n-nodes-base.if',2.2,[X+900,Y],ifc,{'onError':'continueErrorOutput'})
base('Code_B_ResumeBlocked','n8n-nodes-base.code',2,[X+900,Y+220],
 {'jsCode':"throw new Error('RESUME_NOT_ALLOWED: job is not in the expected needs_review state (WordPress only, no SNS). Nothing was changed or sent.');"})
rk=N['HTTP_ReadApprovedKR']; re_=N['HTTP_ReadApprovedEN']
def clone_http(name,src,idexpr,pos):
    p=copy.deepcopy(src['parameters'])
    p['url']=re.sub(r"\$\('Code_PollAndParse'\)\.first\(\)\.json\.(kr|en)PostId",lambda m:"$('Code_B_ResumeConfig').first().json."+m.group(1)+"PostId",p['url'])
    assert 'Code_B_ResumeConfig' in p['url'],p['url']
    base(name,'n8n-nodes-base.httpRequest',4.2,pos,p,{'credentials':src['credentials'],'onError':'continueErrorOutput'})
clone_http('HTTP_ResumeReadKR',rk,None,[X+1200,Y])
clone_http('HTTP_ResumeReadEN',re_,None,[X+1500,Y])
FC='Code_B_FailureContext'
def link(a,main0,err=True,main1=None):
    C[a]={'main':[[{'node':main0,'type':'main','index':0}]]+([[{'node':FC,'type':'main','index':0}]] if err else [])}
base('Code_B_ModeSelect','n8n-nodes-base.code',2,[-300,1440],{'jsCode':"// Test switch: true = resume the SNS stage of the published NMIXX pair (2072/2074). false = normal approval check.\nconst RESUME_SNS_ONLY = true;\nreturn [{json:{resumeMode:RESUME_SNS_ONLY}}];"})
ifm=copy.deepcopy(N['IF_B_Callback']['parameters'])
ifm['conditions']['conditions'][0]['id']='IF_B_ResumeMode'
ifm['conditions']['conditions'][0]['leftValue']="={{ $json.resumeMode === true }}"
base('IF_B_ResumeMode','n8n-nodes-base.if',2.2,[-600,1440],ifm,{})
C['Manual_B_Check']={'main':[[{'node':'Code_B_ModeSelect','type':'main','index':0}]]}
C['Code_B_ModeSelect']={'main':[[{'node':'IF_B_ResumeMode','type':'main','index':0}]]}
C['IF_B_ResumeMode']={'main':[[{'node':'Code_B_ResumeConfig','type':'main','index':0}],[{'node':'Code_B_RuntimeConfig','type':'main','index':0}]]}
C['Code_B_ResumeConfig']={'main':[[{'node':'Postgres_B_ResumeReopen','type':'main','index':0}]]}
link('Postgres_B_ResumeReopen','IF_B_Reopened')
C['IF_B_Reopened']={'main':[[{'node':'HTTP_ResumeReadKR','type':'main','index':0}],[{'node':'Code_B_ResumeBlocked','type':'main','index':0}],[{'node':FC,'type':'main','index':0}]]}
link('HTTP_ResumeReadKR','HTTP_ResumeReadEN')
link('HTTP_ResumeReadEN','Code_FinalPostContext')
base('Note_B_Resume','n8n-nodes-base.stickyNote',1,[X-20,Y-260],{'content':'## SNS RESUME (엔믹스 2072/2074)\nManual_B_Check 를 실행하면 SNS 이어서 실행 모드(Code_B_ModeSelect: true)로 진행됩니다','width':520,'height':200,'color':4})

# ===== B3f additions =====
# (a) Wait node must NOT use the error-output setting (n8n ends the run after resume with it)
N['Wait_5Minutes'].pop('onError',None)
C['Wait_5Minutes']={'main':[[{'node':'HTTP_Buffer1_RecheckKR','type':'main','index':0}]]}
# (b) resume config carries the stage
N['Code_B_ResumeConfig']['parameters']['jsCode']=rep(N['Code_B_ResumeConfig']['parameters']['jsCode'],
  "callbackAuthorized:true,","resumeStage:'buffer1', callbackAuthorized:true,")
# (c) reopen SQL supports stage 'sns' and 'buffer1'
sql2="""-- $1 job key, $2 new owner (this execution), $3 Telegram update id, $4 stage ('sns' or 'buffer1').
-- sns: needs_review job with exactly the 2 confirmed WordPress steps and no SNS saved.
-- buffer1: SNS saved, exactly 4 confirmed steps (wp_kr, wp_en, buffer2_bluesky, buffer2_facebook), no Buffer1 step exists, 5-minute gap passed.
WITH job AS MATERIALIZED (
 SELECT * FROM trendhot_v3.dispatch_jobs WHERE job_key=$1::text FOR UPDATE
), ok AS (
 SELECT j.job_key FROM job j
 WHERE EXISTS(SELECT 1 FROM public.pending_approvals p WHERE p.kr_post_id=j.kr_post_id AND p.en_post_id=j.en_post_id AND p.status='processing')
 AND (
  ($4::text='sns' AND j.state='needs_review' AND j.sns_payload IS NULL
    AND (SELECT count(*) FROM trendhot_v3.dispatch_steps s WHERE s.job_key=j.job_key)=2
    AND (SELECT count(*) FROM trendhot_v3.dispatch_steps s WHERE s.job_key=j.job_key AND s.step_key IN('wp_kr','wp_en') AND s.state='confirmed')=2)
  OR
  ($4::text='buffer1' AND j.state IN('processing','needs_review') AND j.sns_payload IS NOT NULL AND j.buffer1_not_before<=now()
    AND (SELECT count(*) FROM trendhot_v3.dispatch_steps s WHERE s.job_key=j.job_key)=4
    AND (SELECT count(*) FROM trendhot_v3.dispatch_steps s WHERE s.job_key=j.job_key AND s.step_key IN('wp_kr','wp_en','buffer2_bluesky','buffer2_facebook') AND s.state='confirmed')=4)
 )
), jr AS (
 UPDATE trendhot_v3.dispatch_jobs j SET state='processing',owner=$2::text,lease_until=now()+interval '45 minutes',last_error=NULL,updated_at=now()
 FROM ok WHERE j.job_key=ok.job_key RETURNING j.job_key
), ur AS (
 UPDATE trendhot_v3.telegram_updates u SET state='processing',claim_owner=$2::text,lease_until=now()+interval '45 minutes',error_message=NULL,updated_at=now()
 FROM jr WHERE u.bot_key='trendhot_main' AND u.update_id=$3::bigint AND u.state IN('needs_review','processing') RETURNING u.update_id
)
SELECT (EXISTS(SELECT 1 FROM jr) AND EXISTS(SELECT 1 FROM ur)) AS reopened,
 (SELECT sns_payload FROM trendhot_v3.dispatch_jobs WHERE job_key=$1::text) AS sns_payload;
"""
N['Postgres_B_ResumeReopen']['parameters']['query']=sql2
N['Postgres_B_ResumeReopen']['parameters']['options']['queryReplacement']="={{ [$('Code_B_ResumeConfig').first().json.jobKey,String($execution.id),$('Code_B_ResumeConfig').first().json.updateId,$('Code_B_ResumeConfig').first().json.resumeStage] }}"
# (d) FinalPostContext emits resumeStage
fj=N['Code_FinalPostContext']['parameters']
fj['jsCode']=rep(fj['jsCode'],"let approval, kr, en, aliasesSrc, jobKeyOut, updateIdOut;","let approval, kr, en, aliasesSrc, jobKeyOut, updateIdOut, stageOut = '';")
fj['jsCode']=rep(fj['jsCode'],"jobKeyOut = R.jobKey; updateIdOut = R.updateId;","jobKeyOut = R.jobKey; updateIdOut = R.updateId; stageOut = R.resumeStage || '';")
fj['jsCode']=rep(fj['jsCode'],"return [{ json: { jobKey: jobKeyOut,","return [{ json: { resumeStage: stageOut, jobKey: jobKeyOut,")
# (e) Buffer1 snapshot: fall back to the saved SNS payload
b1=N['Code_Buffer1_FinalSnapshot']['parameters']
b1['jsCode']=rep(b1['jsCode'],"const data = $('Code_CollectSNSCards').first().json;",
 "let data; try { data = $('Code_CollectSNSCards').first().json; } catch (e) { data = $('Code_B_RestoreSNS').first().json; }")
# (f) stage router + restore node
ifs=copy.deepcopy(N['IF_B_Callback']['parameters'])
ifs['conditions']['conditions'][0]['id']='IF_B_Buffer1Stage'
ifs['conditions']['conditions'][0]['leftValue']="={{ $json.resumeStage === 'buffer1' }}"
base('IF_B_Buffer1Stage','n8n-nodes-base.if',2.2,[-100,1900],ifs,{})
base('Code_B_RestoreSNS','n8n-nodes-base.code',2,[-100,2100],{'jsCode':"""// Buffer1-only resume: restore the SNS payload that was saved in the DB before Buffer2 was sent.
let p = $('Postgres_B_ResumeReopen').first().json.sns_payload;
if (typeof p === 'string') p = JSON.parse(p);
if (!p || !p.finalPosts || !p.sourceRendered || !p.snsValidated) throw new Error('RESUME_SNS_PAYLOAD_MISSING_NOTHING_SENT');
return [{ json: p }];"""},{'onError':'continueErrorOutput'})
C['Code_FinalPostContext']={'main':[[{'node':'IF_B_Buffer1Stage','type':'main','index':0}],[{'node':FC,'type':'main','index':0}]]}
C['IF_B_Buffer1Stage']={'main':[[{'node':'Code_B_RestoreSNS','type':'main','index':0}],[{'node':'Code_BuildSNSPrompt','type':'main','index':0}]]}
C['Code_B_RestoreSNS']={'main':[[{'node':'HTTP_Buffer1_RecheckKR','type':'main','index':0}],[{'node':FC,'type':'main','index':0}]]}

# (g) Telegram_PublishDone: "}}" inside the expression closed it early -> invalid syntax
tp=N['Telegram_PublishDone']['parameters']
tp['jsonBody']=rep(tp['jsonBody'],"link_preview_options:{is_disabled:true}} }}","link_preview_options:{is_disabled:true} } }}")

d['name']='TrendHot_B_B3g_2026-10-28 (SNS resume)'
json.dump(d,open(OUT,'w'),ensure_ascii=False,indent=1)
print(len(d['nodes']))
