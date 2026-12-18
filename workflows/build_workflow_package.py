"""
build_workflow_package.py - 전체 워크플로우 패키징 스크립트

[개요]
Workflow A, B, M의 최종 JSON 파일들을 하나의 n8n 임포트 패키지로 묶습니다.
운영자가 n8n에 한 번에 가져올 수 있는 형태로 출력합니다.

[원칙] API를 호출하지 않으며, 로컬 파일만 조합합니다.

Build complete import files from the three latest operator exports. Never call APIs.
"""
from pathlib import Path
import copy, hashlib, json, re, uuid, zipfile

ROOT=Path(__file__).resolve().parent
REPO=ROOT.parents[2]
SCRATCH=REPO.parent
UPLOAD=SCRATCH/'upload'
OUT=SCRATCH/'TrendHot_Complete_20261021'
OUT.mkdir(exist_ok=True)
SOURCES={'A':'TrendHot A STRUCTURE3 CLUSTER TEST.json',
         'B':'TrendHot_B_TEST_INTEGRATED (3).json','R':'TrendHot_B_RESUME_1820_1822 (1).json'}
source={k:json.loads((UPLOAD/v).read_text()) for k,v in SOURCES.items()}
def nodes(w): return {n['name']:n for n in w['nodes']}
def read(name): return (ROOT/name).read_text()
def clone(w,name):
    w=copy.deepcopy(w)
    for k in ['id','versionId','activeVersionId','versionCounter','createdAt','updatedAt','triggerCount','meta','staticData','shared','scopes']:
        w.pop(k,None)
    w.update(name=name,active=False,pinData={},tags=[])
    w.setdefault('settings',{}).update(timezone='Asia/Seoul',saveDataErrorExecution='all',saveDataSuccessExecution='all',saveManualExecutions=True)
    for n in w['nodes']:
        if n['type'].endswith(('.scheduleTrigger','.telegramTrigger')):n['disabled']=True
    return w
def add(w,name,typ,params,pos=(0,0),version=2,error=None):
    n={'id':str(uuid.uuid5(uuid.NAMESPACE_URL,'trendhot247/'+w['name']+'/'+name)),
       'name':name,'type':'n8n-nodes-base.'+typ,'typeVersion':version,'position':list(pos),'parameters':params}
    if error:n['onError']=error
    w['nodes'].append(n)
    return n
def code(w,name,s,pos=(0,0),error='continueErrorOutput'):
    return add(w,name,'code',{'mode':'runOnceForAllItems','jsCode':s},pos,2,error)
def edge(w,a,b,port=0):
    outs=w['connections'].setdefault(a,{'main':[]})['main']
    while len(outs)<=port:outs.append([])
    outs[port]=[{'node':b,'type':'main','index':0}]
def error_edge(w,name):edge(w,name,'Code_B_FailureContext',2 if nodes(w)[name]['type'].endswith('.if')else 1)
def js(w,name,s): nodes(w)[name]['parameters']['jsCode']=s
def conditional(w,name,expression,pos=(0,0)):
    return add(w,name,'if',{'conditions':{'options':{'caseSensitive':True,'leftValue':'','typeValidation':'strict','version':2},
      'conditions':[{'id':name,'leftValue':expression,'rightValue':'','operator':{'type':'boolean','operation':'true','singleValue':True}}],
      'combinator':'and'},'options':{}},pos,2.2)

# A: preserve every accepted article/image/CP4 node. Only approval persistence is repaired.
a=clone(source['A'],'TrendHot A COMPLETE TEST')
js(a,'Code_SaveApprovalData',"""const data=$input.first().json;
const ids=[Number(data.krPostId),Number(data.enPostId)];
if(ids.some(id=>!Number.isSafeInteger(id)||id<=0)||ids[0]===ids[1])throw new Error('APPROVAL_POST_IDS_INVALID');
const p=$('Code_응답파싱').first().json,fc=$('Code_FinalContent').first().json;
return [{json:{...data,approvalInsertValues:[...ids,String(p.blueskyPost||p.xPost||''),
 String(p.facebookPost||p.threadsPost||''),String(p.xPost||''),String(p.threadsPost||''),
 String(p.instaPost||''),String(fc.finalImageUrl||fc.uploadedImageUrl||''),String(fc.korTitle||'')]}}];
"""
)
an=nodes(a)
an['Postgres_SaveApprovalData']['parameters']={'operation':'executeQuery','query':"""WITH saved AS (
 INSERT INTO public.pending_approvals(kr_post_id,en_post_id,status,bluesky_text,facebook_text,x_text,threads_text,instagram_text,image_url,article_title)
 VALUES($1::bigint,$2::bigint,'pending',$3::text,$4::text,$5::text,$6::text,$7::text,$8::text,$9::text)
 ON CONFLICT(kr_post_id,en_post_id) DO NOTHING RETURNING id
) SELECT EXISTS(SELECT 1 FROM saved) OR EXISTS(
 SELECT 1 FROM public.pending_approvals p WHERE p.kr_post_id=$1::bigint AND p.en_post_id=$2::bigint
 AND p.status='pending' AND p.approved_at IS NULL
 AND NOT EXISTS(SELECT 1 FROM trendhot_v3.dispatch_jobs j WHERE j.kr_post_id=p.kr_post_id AND j.en_post_id=p.en_post_id)
) AS approval_saved;""",'options':{'queryBatching':'single','queryReplacement':'={{ $json.approvalInsertValues }}'}}
code(a,'Code_ApprovalSavedGuard',"if($input.first().json.approval_saved!==true)throw new Error('APPROVAL_ALREADY_HANDLED_DO_NOT_RESET');return $input.all();",(3200,500),None)
edge(a,'Postgres_SaveApprovalData','Code_ApprovalSavedGuard');edge(a,'Code_ApprovalSavedGuard','Telegram_Approval')

# Common SNS code is the actual operator-installed, reviewed-alias version from R.
shared=['Code_FinalPostContext','Code_BuildSNSPrompt','Code_ValidateSNS','Code_RenderSNSCards','Code_CollectSNSCards','Code_Buffer2Prep','Code_Buffer1Prep']
def common(w,recovery=False):
    n=nodes(w);r=nodes(source['R'])
    n['Wait_5Minutes']['parameters'].update(amount=5,unit='minutes')
    for name,node in n.items():
        if node['type'].endswith('.httpRequest') and (name.startswith('HTTP_Read') or '_Recheck' in name):
            assert node['parameters'].get('method','GET')=='GET'
            node['parameters']['method']='GET'
    for name in shared:
        s=r[name]['parameters']['jsCode']
        if name=='Code_FinalPostContext' and not recovery:
            s=s.replace('HTTP_ReadPublishedKR','HTTP_PublishKR').replace('HTTP_ReadPublishedEN','HTTP_PublishEN')
        if name=='Code_BuildSNSPrompt':
            marker='const system = `'
            assert s.count(marker)==1
            s=s.replace(marker,"""// A uniquely reviewed spelling is a schema constraint, never an AI-invented translation.
if(resolvedAlbumAliases.length===1){
 schema.properties.entities.properties.albumStatus={type:'string',enum:['named_in_final_post']};
 schema.properties.entities.properties.albumEnglish={type:'string',enum:[resolvedAlbumAliases[0].name]};
}
"""+marker)
        # Named success-output reads must not resolve to a connected error output.
        s=re.sub(r"(\$\(['\"][^'\"]+['\"]\))\.first\(\)",r'\1.first(0, 0)',s)
        n[name]['parameters']['jsCode']=s
    # Keep account tokens only in the existing HTTP nodes, not emitted Code-node output.
    for name in ['Code_Buffer2Prep','Code_Buffer1Prep']:
        s=n[name]['parameters']['jsCode']
        s=re.sub(r"const TOKEN = '[^']*';",'// Authorization stays in the HTTP credential/header configuration.',s)
        s=s.replace(',authToken:TOKEN','')
        n[name]['parameters']['jsCode']=s
    http=n['HTTP_GenerateSNS'];http['onError']='continueRegularOutput';http['retryOnFail']=False
    http['parameters'].setdefault('options',{}).update(timeout=120000,response={'response':{'neverError':True,'responseFormat':'json'}})
    code(w,'Code_CheckSNSResponse',read('CheckSNSResponse.js'),(-200,900))
    edge(w,'HTTP_GenerateSNS','Code_CheckSNSResponse');w['connections']['HTTP_GenerateSNS']['main']=w['connections']['HTTP_GenerateSNS']['main'][:1]
    edge(w,'Code_CheckSNSResponse','Code_ValidateSNS');error_edge(w,'Code_CheckSNSResponse')
    js(w,'Code_B_FailureContext',read('FailureDetails.js'))
    conditional(w,'IF_B_FailureHasClaim','={{ $json.canRecordFailure === true }}',(800,1600))
    edge(w,'Code_B_FailureContext','IF_B_FailureHasClaim')
    edge(w,'IF_B_FailureHasClaim','Postgres_B_RecordFailure')
    edge(w,'IF_B_FailureHasClaim','Code_B_FailureStop',1)
    js(w,'Code_B_FailureStop',"const d=$('Code_B_FailureContext').first(0,0).json;throw new Error('B_NEEDS_REVIEW | execution='+String($execution.id)+' | '+d.reason);")
    # Preserve failure notification and append the scrubbed original reason.
    s=n['Code_B_ReviewNotify']['parameters']['jsCode']
    s=s.replace("'\\n글: '","'\\n원인: '+$('Code_B_FailureContext').first(0,0).json.reason+'\\n글: '")
    n['Code_B_ReviewNotify']['parameters']['jsCode']=s
    q=n['Postgres_B_RecordFailure']['parameters']['query']
    q=q.replace("WHERE job_key=$1::text AND owner=$2::text AND state='confirmed'", "WHERE job_key=$1::text AND state='confirmed'")
    n['Postgres_B_RecordFailure']['parameters']['query']=q

b=clone(source['B'],'TrendHot B COMPLETE TEST')
common(b)
bn=nodes(b)
config=source['B']['nodes'][next(i for i,n in enumerate(source['B']['nodes'])if n['name']=='Code_B_RuntimeConfig')]['parameters']['jsCode']
aliases=json.loads((ROOT.parent/'V2.4.6-album-alias/Reviewed_Name_Registry.json').read_text())
config=config.replace('verifiedNameAliases:[]','verifiedNameAliases:'+json.dumps(aliases,ensure_ascii=False)).replace('manualDispatchEnabled:false','manualDispatchEnabled:true')
js(b,'Code_B_RuntimeConfig',config)

# Manual keyword commands call the same complete A, embedded as a supported JSON sub-workflow.
# There is no separately imported A ID for the operator to type or bind.
p=bn['Code_PollAndParse']['parameters']['jsCode']
old="return [{json:{...base,route:'manual_review',reason:'MANUAL_ACCEPTED_A_TARGET_NOT_CONFIGURED',chatId:ALLOWED}}];"
assert old in p
p=p.replace(old,"return [{json:{...base,route:'manual_article',hasManualArticle:true,chatId:ALLOWED,message:m}}];")
js(b,'Code_PollAndParse',p)
conditional(b,'IF_B_ManualArticle',"={{ $('Code_PollAndParse').first(0,0).json.route === 'manual_article' }}",(-1500,1100))
edge(b,'IF_B_Idle','IF_B_ManualArticle',1);edge(b,'IF_B_ManualArticle','Postgres_B_EndOther',1);error_edge(b,'IF_B_ManualArticle')
manualLease=add(b,'Postgres_B_ManualLease','postgres',{'operation':'executeQuery','query':"""WITH leased AS (
 UPDATE trendhot_v3.telegram_updates SET lease_until=now()+interval '45 minutes',updated_at=now()
 WHERE bot_key='trendhot_main' AND update_id=$1::bigint AND state='processing' AND claim_owner=$2::text
 AND lease_until>now() RETURNING update_id
) SELECT EXISTS(SELECT 1 FROM leased) AS manual_acquired;""",'options':{'queryBatching':'single','queryReplacement':"={{ [$('Code_PollAndParse').first(0,0).json.updateId,String($execution.id)] }}"}},(-1250,1100),2.6,'continueErrorOutput')
manualLease['credentials']=copy.deepcopy(bn['Postgres_B_ClaimInbox']['credentials'])
code(b,'Code_B_ManualPayload',"""if($input.first().json.manual_acquired!==true)throw new Error('MANUAL_LEASE_NOT_ACQUIRED');
const p=$('Code_PollAndParse').first(0,0).json;
if(p.route!=='manual_article'||p.message?.from?.is_bot!==false)throw new Error('MANUAL_MESSAGE_NOT_AUTHORIZED');
return [{json:{message:p.message}}];""",(-1000,1100))
execute=add(b,'Execute_A_Manual','executeWorkflow',{'source':'parameter','workflowJson':json.dumps(a,ensure_ascii=False),
 'mode':'once','options':{'waitForSubWorkflow':True}},(-750,1100),1,'continueErrorOutput')
execute['alwaysOutputData']=True
finish=add(b,'Postgres_B_ManualFinish','postgres',{'operation':'executeQuery','query':"""WITH finished AS (
 UPDATE trendhot_v3.telegram_updates SET state='succeeded',processed_at=now(),updated_at=now()
 WHERE bot_key='trendhot_main' AND update_id=$1::bigint AND claim_owner=$2::text AND state='processing'
 AND lease_until>now() RETURNING update_id
) SELECT EXISTS(SELECT 1 FROM finished) AS manual_completed;""",'options':{'queryBatching':'single','queryReplacement':"={{ [$('Code_PollAndParse').first(0,0).json.updateId,String($execution.id)] }}"}},(-500,1100),2.6,'continueErrorOutput')
finish['credentials']=copy.deepcopy(manualLease['credentials'])
code(b,'Code_B_ManualDone',"if($input.first().json.manual_completed!==true)throw new Error('MANUAL_FINISH_NOT_CONFIRMED');return [{json:{result:'MANUAL_A_COMPLETED',publicPublishing:false,bufferRequests:false,next:'Review the new Telegram draft request before approving.'}}];",(-250,1100))
chain=['IF_B_ManualArticle','Postgres_B_ManualLease','Code_B_ManualPayload','Execute_A_Manual','Postgres_B_ManualFinish','Code_B_ManualDone']
for x,y in zip(chain,chain[1:]):edge(b,x,y)
for name in chain[1:]:error_edge(b,name)

# Recovery: reuse the original human approval, never re-publish WordPress.
r=clone(source['R'],'TrendHot SNS RESUME 1820_1822')
common(r,True)
rn=nodes(r)
guard=nodes(source['R'])['Code_ResumeReadGuard']['parameters']['jsCode']
assert "j.owner!=='21595'" in guard and 'Number(u.attempt_count)!==4' in guard
guard=guard.replace("j.owner!=='21595'","!/^[1-9]\\d*$/.test(String(j.owner))")
guard=guard.replace("u.claim_owner!=='21595'","u.claim_owner!==j.owner")
guard=guard.replace('Number(u.attempt_count)!==4','(!Number.isSafeInteger(Number(u.attempt_count))||Number(u.attempt_count)<2)')
guard=guard.replace("originalOwner: '21595'","originalOwner: j.owner, originalAttempt: Number(u.attempt_count)")
js(r,'Code_ResumeReadGuard',guard)
q=rn['Postgres_ResumeClaim']['parameters']['query']
for old,new in [("$1::text<>'21595'","$1::text<>$3::text"),("j.owner='21595'","j.owner=$3::text"),
                ("u.claim_owner='21595'","u.claim_owner=$3::text"),('u.attempt_count=4','u.attempt_count=$4::integer')]:
    assert q.count(old)==1
    q=q.replace(old,new)
rn['Postgres_ResumeClaim']['parameters']['query']=q
rn['Postgres_ResumeClaim']['parameters']['options']['queryReplacement']="={{ [String($execution.id),JSON.stringify($('Code_ResumeReadGuard').first(0,0).json.snapshot),$('Code_ResumeReadGuard').first(0,0).json.originalOwner,$('Code_ResumeReadGuard').first(0,0).json.originalAttempt] }}"
js(r,'Code_CheckApprovalData',"""const saved=$('Code_ResumeReadGuard').first(0,0).json;
const checked=$('Code_ResumeVerifyPublished').first(0,0).json;
if(saved.originalHumanApprovalVerified!==true||checked.finalContextValidated!==true)throw new Error('RESUME_ORIGINAL_APPROVAL_REQUIRED');
return [{json:{approvalAcquired:true,approvalId:32,krPostId:1820,enPostId:1822}}];""")
# Move validation in front of the atomic claim. Existing persistent API intents remain after it.
edge(r,'IF_ResumeEnabled','Code_CheckApprovalData')
edge(r,'Code_ValidateSNS','Postgres_ResumeClaim')
edge(r,'Postgres_ResumeClaim','Code_PollAndParse')
code(r,'Code_ResumeRestoreValidated',"if($('Code_PollAndParse').first(0,0).json.resumeAuthorized!==true)throw new Error('RESUME_CLAIM_REQUIRED');return [{json:$('Code_ValidateSNS').first(0,0).json}];",(200,900))
edge(r,'Code_PollAndParse','Code_ResumeRestoreValidated');edge(r,'Code_ResumeRestoreValidated','Code_RenderSNSCards');error_edge(r,'Code_ResumeRestoreValidated')

# A separate one-click check has no state-writing, publishing, Buffer, media-upload or Telegram node.
preview_names=['Manual_Resume_1820_1822','Code_B_RuntimeConfig','Postgres_ResumeReadOnly','Code_ResumeReadGuard',
 'HTTP_ReadPublishedKR','HTTP_ReadPublishedEN','Code_ResumeVerifyPublished','Code_CheckApprovalData','Code_FinalPostContext',
 'Code_BuildSNSPrompt','HTTP_GenerateSNS','Code_CheckSNSResponse','Code_ValidateSNS','Code_RenderSNSCards']
preview=clone(r,'TrendHot SNS CHECK 1820_1822')
preview['nodes']=[copy.deepcopy(nodes(r)[name]) for name in preview_names]
preview['connections']={}
for x,y in zip(preview_names,preview_names[1:]):edge(preview,x,y)
js(preview,'Code_B_RuntimeConfig',rn['Code_B_RuntimeConfig']['parameters']['jsCode'].replace('const resumeEnabled = true;','const resumeEnabled = false;'))
code(preview,'Code_PreviewSummary',read('PreviewSummary.js'),(2000,700),None)
edge(preview,'Code_RenderSNSCards','Code_PreviewSummary')
# The preflight has no claimed inbox/job. Its error route never writes any business row.
failure=read('FailureDetails.js')
failure=failure.replace("try { p = $('Code_PollAndParse').first(0, 0)?.json || {}; } catch {}",'// No job/inbox claim in this workflow.')
code(preview,'Code_B_FailureContext',failure,(1200,1200),None)
code(preview,'Code_PreviewFailed',"const d=$input.first().json;throw new Error('SNS_CHECK_FAILED | execution='+String($execution.id)+' | '+d.reason);",(1500,1200),None)
edge(preview,'Code_B_FailureContext','Code_PreviewFailed')
for name in preview_names[1:]:
    n=nodes(preview)[name]
    if name=='HTTP_GenerateSNS':continue
    n['onError']='continueErrorOutput';error_edge(preview,name)

files={'01_TrendHot_A_COMPLETE.json':a,'02_TrendHot_B_COMPLETE.json':b,
       '03_TrendHot_SNS_CHECK.json':preview,'04_TrendHot_SNS_RESUME.json':r}
for filename,w in files.items():
    p=OUT/filename;p.write_text(json.dumps(w,ensure_ascii=False,indent=2)+'\n');p.chmod(0o600)
audit={'result':'WHOLE_WORKFLOWS_PREPARED','sources':{k:{'filename':v,'sha256':hashlib.sha256((UPLOAD/v).read_bytes()).hexdigest(),
  'nodeCount':len(source[k]['nodes'])} for k,v in SOURCES.items()},
  'outputs':{f:{'name':w['name'],'nodes':len(w['nodes']),'sha256':hashlib.sha256((OUT/f).read_bytes()).hexdigest()}for f,w in files.items()},
  'scope':'Prepared complete private imports only. No live API, n8n execution or business DB access.',
  'latest21660RootCause':'Not established from workflow exports; no saved execution data supplied.',
  'aArticleBodyAndQualityNodes':'Unchanged; only approval persistence parameters and guard added.',
  'manualA':'Embedded complete A, Execute Sub-workflow Parameter source; no workflow ID edits.',
  'recoverySQL':'Same original locked SQL structure; previous owner/attempt are values bound from read-only guards. Original WP receipt owner21330 stays fixed.',
  'importDefaults':'All inactive; all schedules disabled. B manual receiver is enabled but requires an actual authorized inbox update. CHECK has no external posting or business writes.'}
(ROOT/'Build_Audit.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2)+'\n')
(ROOT/'Resume_Claim.sql').write_text(q+'\n')
(ROOT/'Resume_ReadGuard.js').write_text(guard+'\n')
print(json.dumps({'files':list(files),'nodeCounts':{k:len(w['nodes'])for k,w in files.items()},'apiCalls':0}))
