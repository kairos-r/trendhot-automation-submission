#!/usr/bin/env python3
"""
build_guides.py - 운영 가이드 문서 자동 생성기

[개요]
워크플로우 JSON 파일들에서 노드 정보를 추출하여
시스템 운영 가이드 문서(Markdown)를 자동으로 생성합니다.

[주요 기능]
1. 각 워크플로우의 노드 목록 및 연결 관계 추출
2. 보안 검사: 토큰, API 키, 관리자 ID 등 민감 정보 자동 제거
3. 최종 가이드 문서와 번들 디렉토리 생성

[사용법] python3 build_guides.py <워크플로우 JSON 디렉토리> [번들 출력 디렉토리]

Builds docs/final/TRENDHOT_FINAL_AI_GUIDE.md from src/*.md + generated appendices.
All text that goes into the guide / bundle is sanitized (no tokens, no chat id).
"""
import json, re, sys, os, collections, hashlib, glob

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'src')
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
EXPORT_DIR = sys.argv[1] if len(sys.argv) > 1 else '/home/claude'
BUNDLE_DIR = sys.argv[2] if len(sys.argv) > 2 else None
FILES = {'A': '58_TrendHot_A_FINAL_AUTO_2026-10-30a.json', 'B': '57_TrendHot_B_FINAL_AUTO_2026-10-30a.json', 'M': '55_TrendHot_M_MANUAL_i.json',
         'A0': '46_TrendHot_A_FINAL_AUTO_c.json', 'B0': '43_TrendHot_B_FINAL_AUTO.json'}

TOKEN_RE = re.compile(r'\b\d{8,11}:[A-Za-z0-9_-]{30,}\b')
BEARER_RE = re.compile(r'(Bearer\s+)(?!<)[A-Za-z0-9_.\-]{12,}')
CHAT_RE = re.compile(r'\b<ADMIN_CHAT_ID>\b')

def sanitize(s):
    s = TOKEN_RE.sub('<TELEGRAM_BOT_TOKEN>', s)
    s = BEARER_RE.sub(r'\1<BUFFER_TOKEN>', s)
    s = CHAT_RE.sub('<ADMIN_CHAT_ID>', s)
    return s

def assert_clean(s, label):
    assert not TOKEN_RE.search(s), 'telegram token left in ' + label
    assert not re.search(r'Bearer\s+(?!<|\$|\{|\'|")[A-Za-z0-9_.\-]{12,}', s), 'bearer token left in ' + label
    assert not CHAT_RE.search(s), 'chat id left in ' + label

def sha(path):
    return hashlib.sha256(open(path, 'rb').read()).hexdigest()

def load(k):
    return json.load(open(os.path.join(EXPORT_DIR, FILES[k]), encoding='utf-8'))

def order(wf):
    conn = wf['connections']
    indeg = collections.Counter()
    for s, c in conn.items():
        for outs in c.get('main', []):
            for t in outs:
                indeg[t['node']] += 1
    starts = [n['name'] for n in wf['nodes'] if indeg[n['name']] == 0 and n['name'] in conn and n['type'] != 'n8n-nodes-base.stickyNote']
    seen = []
    st = list(reversed(starts))
    while st:
        x = st.pop()
        if x in seen:
            continue
        seen.append(x)
        for outs in reversed(conn.get(x, {}).get('main', [])):
            for t in reversed(outs):
                if t['node'] not in seen:
                    st.append(t['node'])
    rest = [n['name'] for n in wf['nodes'] if n['name'] not in seen and n['type'] != 'n8n-nodes-base.stickyNote']
    return seen, rest, starts

def one_line(s, n):
    s = re.sub(r'\s+', ' ', str(s)).strip()
    return s if len(s) <= n else s[:n] + ' …'

def describe(n):
    t = n['type'].split('.')[-1]
    p = n['parameters']
    pj = json.dumps(p, ensure_ascii=False)
    bits = []
    if t == 'code':
        code = p.get('jsCode', '')
        m = re.search(r'^\s*//\s*(.+)$', code, re.M)
        bits.append(f'code {len(code)} chars' + (f' — "{one_line(m.group(1), 110)}"' if m else ''))
    elif t == 'httpRequest':
        bits.append(f"{p.get('method', 'GET')} {one_line(p.get('url', ''), 120)}")
        opt = p.get('options', {})
        if opt.get('batching'):
            bits.append('batching ' + json.dumps(opt['batching'].get('batch', {})))
        if opt.get('timeout'):
            bits.append(f"timeout {opt['timeout']} ms")
        if 'neverError' in json.dumps(opt):
            bits.append('neverError')
    elif t == 'postgres':
        bits.append(f"{p.get('operation', 'executeQuery')}: {one_line(p.get('query', ''), 700)}")
    elif t == 'telegram':
        bits.append(f"{p.get('resource', '')}/{p.get('operation', '')} text={one_line(p.get('text', ''), 220)}")
    elif t == 'wordpress':
        bits.append(f"{p.get('resource', '')}/{p.get('operation', '')}")
    elif t in ('if', 'switch'):
        bits.append('branch: ' + one_line(json.dumps(p.get('conditions', p.get('rules', '')), ensure_ascii=False), 300))
    elif t == 'wait':
        bits.append('wait ' + one_line(json.dumps({k: v for k, v in p.items() if k != 'options'}), 90))
    elif t == 'scheduleTrigger':
        bits.append('schedule ' + one_line(json.dumps(p.get('rule', {})), 200))
    elif t == 'rssFeedRead':
        bits.append(p.get('url', ''))
    elif t == 'merge':
        bits.append('merge ' + one_line(pj, 100))
    if 'gpt-6-luna' in pj:
        bits.append('MODEL gpt-6-luna')
    if '/v1/responses' in pj or 'web_search' in pj:
        bits.append('Responses API / web_search')
    return t, '; '.join(bits)

def catalogue(key, wf, base=None):
    seen, rest, starts = order(wf)
    baseN = {n['name']: n for n in base['nodes']} if base else {}
    N = {n['name']: n for n in wf['nodes']}
    out = []
    out.append(f"Workflow name: `{wf['name']}` · {len(wf['nodes'])} nodes (incl. sticky notes) · start nodes: {', '.join('`'+s+'`' for s in starts)}\n")
    if base:
        out.append('Marker: **NEW** = not in A · **PATCHED** = exists in A with different parameters · (no marker) = identical to A.\n')
    out.append('| # | Node | Type | Credential | What it does / key parameters | → next | flags |')
    out.append('|---|---|---|---|---|---|---|')
    for i, nm in enumerate(seen, 1):
        n = N[nm]
        t, d = describe(n)
        cred = ', '.join(c.get('name', '?') for c in (n.get('credentials') or {}).values())
        outs = [[x['node'] for x in o] for o in wf['connections'].get(nm, {}).get('main', [])]
        nxt = ' ; '.join(('['+str(j)+'] ' if len(outs) > 1 else '') + ', '.join(o) for j, o in enumerate(outs) if o)
        flags = []
        if n.get('onError'):
            flags.append('onError=' + n['onError'])
        if n.get('retryOnFail'):
            flags.append('retry')
        if n.get('disabled'):
            flags.append('DISABLED')
        if base:
            if nm not in baseN:
                flags.append('**NEW**')
            elif json.dumps(baseN[nm]['parameters'], sort_keys=True) != json.dumps(n['parameters'], sort_keys=True):
                flags.append('**PATCHED**')
        row = f"| {i} | `{nm}` | {t} | {cred} | {d.replace('|', '\\|')} | {nxt.replace('|', '\\|')} | {' '.join(flags)} |"
        out.append(row)
    if rest:
        out.append('\nNodes **not reachable** from a start node (dead / detached — never run): ' + ', '.join('`'+r+'`' for r in rest))
        for r in rest:
            n = N[r]
            t, d = describe(n)
            out.append(f"- `{r}` ({t}): {d.replace('|', '\\|')}")
    if base:
        gone = [x for x in baseN if x not in N and baseN[x]['type'] != 'n8n-nodes-base.stickyNote']
        out.append('\nNodes of A **removed** in M: ' + ', '.join('`'+g+'`' for g in gone))
    stickies = [n for n in wf['nodes'] if n['type'] == 'n8n-nodes-base.stickyNote']
    for s in stickies:
        out.append(f"\nSticky note `{s['name']}`: {one_line(s['parameters'].get('content', ''), 900)}")
    return '\n'.join(out)

def code_block(lang, text):
    fence = '````' if '```' in text else '```'
    return f'{fence}{lang}\n{text.rstrip()}\n{fence}\n'

def grab(code, start, end_pat):
    a = code.find(start)
    if a < 0:
        return None
    m = re.compile(end_pat, re.S).search(code, a)
    return code[a:m.end()] if m else code[a:a + 3000]

def main():
    A, B, M, A0 = load('A'), load('B'), load('M'), load('A0')
    hashes = {k: sha(os.path.join(EXPORT_DIR, FILES[k])) for k in FILES}
    expected = {'A': '226a50f644d690a669449b3b42e33927db16ddd097200e63a04fc78d9d4134ca',
                'B': '80fd82ee11649d64d68b5696789c6c5fceb523419b79ca23917078762bcb24e4',
                'M': '84026e297259c4e665c8eef63af79aaffe530df8a2735bec911aceda7b241cfe',
                'A0': 'db43dd97a09b176eee024bdb1dd7f4236c8f27f0bc2ba6fbf6522ab2a551b411',
                'B0': '1eb4d5d25050aa5a46b85b0903add515ebb6d72181520fa663b89af27dcc7ead'}
    for k in expected:
        assert hashes[k] == expected[k], f'{k} export differs from the documented build: {hashes[k]}'
    parts = []
    for fn in ('ai_part1.md', 'ai_part2.md'):
        parts.append(open(os.path.join(SRC, fn), encoding='utf-8').read().strip('\n'))

    ap = ['\n---\n\n# APPENDICES (generated from the files; do not edit by hand)\n']
    # A
    ap.append('## Appendix A — Node catalogues\n')
    ap.append('Order = depth-first from the start node following output 0 first; branches are shown in the "→ next" column. Credentials are names only.\n')
    ap.append('### A.1 Workflow A (production 30a) — `58_TrendHot_A_FINAL_AUTO_2026-10-30a.json` (compared with A 28c: **NEW**/**PATCHED** markers show the delta of §7.9)\n')
    ap.append(catalogue('A', A, base=A0))
    ap.append('\n### A.2 Workflow B (production 30a) — `57_TrendHot_B_FINAL_AUTO_2026-10-30a.json` (the patched nodes are listed in §8.13)\n')
    ap.append(catalogue('B', B))
    ap.append('\n### A.3 Workflow M — `55_TrendHot_M_MANUAL_i.json` (compared with A 28c = file 46, its build base)\n')
    ap.append(catalogue('M', M, base=A0))
    # B DDL
    ap.append('\n## Appendix B — Database DDL (repository migrations)\n')
    for f in sorted(glob.glob(os.path.join(REPO, 'database', 'migrations', '*'))):
        ap.append(f'### B.{os.path.basename(f)}\n')
        ap.append(code_block('sql' if f.endswith('.sql') else 'text', open(f, encoding='utf-8').read()))
    # C build_M
    ap.append('\n## Appendix C — `build_M.py` (creates M from A; run `python3 build_M.py <A json> <out json>`)\n')
    ap.append(code_block('python', open(os.path.join(REPO, 'workflows/workflow-m/V1.0.0-manual/build_M.py'), encoding='utf-8').read()))
    ap.append('\n## Appendix C2 — `build_A_fixes.py` (creates A 30a from A 28c)\n')
    ap.append(code_block('python', open(os.path.join(REPO, 'workflows/workflow-a/V1.2.0-claimed-exclusion/build_A_fixes.py'), encoding='utf-8').read()))
    ap.append('\n## Appendix C3 — `build_B_fixes.py` (creates B 30a from B 28)\n')
    ap.append(code_block('python', open(os.path.join(REPO, 'workflows/workflow-b/V1.1.0-sns-fixes/build_B_fixes.py'), encoding='utf-8').read()))
    # D constants
    ap.append('\n## Appendix D — Verbatim constants taken from the exported workflows\n')
    Mn = {n['name']: n for n in M['nodes']}
    pol = Mn['CP0_EditorialPolicy']['parameters']['jsCode']
    ap.append('### D.1 `CP0_EditorialPolicy` (M copy; the full node)\n')
    ap.append(code_block('javascript', pol))
    pm = Mn['Code_M_Parse']['parameters']['jsCode']
    ap.append('### D.2 `Code_M_Parse`\n')
    ap.append(code_block('javascript', pm))
    ap.append('### D.3 `Postgres_M_Claim` SQL\n')
    ap.append(code_block('sql', Mn['Postgres_M_Claim']['parameters'].get('query', '')))
    ap.append('### D.4 `Code_M_BuildSearch`\n')
    ap.append(code_block('javascript', Mn['Code_M_BuildSearch']['parameters']['jsCode']))
    ap.append('### D.5 `Code_M_VerifyPages`\n')
    ap.append(code_block('javascript', Mn['Code_M_VerifyPages']['parameters']['jsCode']))
    ap.append('### D.6 `CP2_SelectCandidates` exclusion regexes (M copy)\n')
    sel = Mn['CP2_SelectCandidates']['parameters']['jsCode']
    for name in ('BANNED', 'ORG_ROUNDUP'):
        m = re.search(r'(?:const|let)\s+' + name + r'\s*=\s*/.*?/[a-z]*\s*;', sel, re.S)
        ap.append(f'`{name}`:\n' + (code_block('javascript', m.group(0)) if m else '_not found_\n'))
    ap.append('### D.7 M quality stop and no-article nodes\n')
    for nm in ('Code_M_QualityStop', 'Code_M_NoArticle', 'Code_M_Context'):
        ap.append(f'**`{nm}`**\n')
        ap.append(code_block('javascript', Mn[nm]['parameters']['jsCode']))
    # E tests
    ap.append('\n## Appendix E — Offline tests (`workflows/workflow-m/V1.0.0-manual/tests/`; A 30a test: `workflows/workflow-a/V1.2.0-claimed-exclusion/tests/t1_claimed_exclusion.js`)\n')
    ap.append('Run: `cd workflows/workflow-m/V1.0.0-manual && for t in tests/t[1-9].js tests/t10.js; do node $t; done` (the harness reads the newest M export; edit the path in `tests/harness.js`). They are mocks: they prove logic, not live behaviour.\n')
    ap.append('| Test | First comment line |\n|---|---|')
    tdir = os.path.join(REPO, 'workflows/workflow-m/V1.0.0-manual/tests')
    for f in sorted(os.listdir(tdir), key=lambda x: (len(x), x)):
        txt = open(os.path.join(tdir, f), encoding='utf-8').read()
        m = re.search(r'^\s*//\s*(.+)$', txt, re.M)
        ap.append(f"| `{f}` | {one_line(m.group(1), 200) if m else ''} |")
    # F B code
    ap.append('\n## Appendix F — Complete Code-node sources of workflow B (sanitized)\n')
    ap.append('Workflow B (production 30a) is the publishing path; its JavaScript is reproduced in full so that SNS rules, validators and Buffer payloads can be read exactly. Placeholders `<TELEGRAM_BOT_TOKEN>`, `<BUFFER_TOKEN>`, `<ADMIN_CHAT_ID>` replace the literals found in the export.\n')
    seenB, restB, _ = order(B)
    NB = {n['name']: n for n in B['nodes']}
    for nm in seenB + restB:
        n = NB[nm]
        if n['type'].endswith('.code'):
            ap.append(f'### F.{nm}\n')
            ap.append(code_block('javascript', n['parameters']['jsCode']))
    text = '\n\n'.join(parts) + '\n' + '\n'.join(ap)
    text = sanitize(text)
    assert_clean(text, 'AI guide')
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'TRENDHOT_FINAL_AI_GUIDE.md')
    open(out, 'w', encoding='utf-8').write(text)
    print('wrote', out, len(text.encode('utf-8')), 'bytes')

    if BUNDLE_DIR:
        os.makedirs(os.path.join(BUNDLE_DIR, 'sanitized_workflows_DO_NOT_IMPORT'), exist_ok=True)
        manifest = {'created': '2026-10-29', 'note': 'Sanitized copies replace secrets by placeholders and MUST NOT be imported into n8n.', 'files': {}}
        for k in FILES:
            raw = open(os.path.join(EXPORT_DIR, FILES[k]), encoding='utf-8').read()
            s = sanitize(raw)
            assert_clean(s, FILES[k])
            json.loads(s)
            name = FILES[k].replace('.json', '.SANITIZED.json')
            p = os.path.join(BUNDLE_DIR, 'sanitized_workflows_DO_NOT_IMPORT', name)
            open(p, 'w', encoding='utf-8').write(s)
            manifest['files'][name] = {'original': FILES[k], 'original_sha256': hashes[k], 'sanitized_sha256': sha(p)}
        json.dump(manifest, open(os.path.join(BUNDLE_DIR, 'MANIFEST.json'), 'w', encoding='utf-8'), indent=2, ensure_ascii=False)
        print('bundle written to', BUNDLE_DIR)

main()
