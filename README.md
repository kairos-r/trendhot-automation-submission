# TrendHot - K-Pop News Blog Automation

> 2026 AI 활용 공모전 제출용 소스 코드  
> SJCU 컴퓨터공학과

## 프로젝트 개요

K-Pop 아티스트 최신 뉴스를 자동으로 수집하여 블로그 기사를 작성하고, 6개 SNS 플랫폼에 최적화된 콘텐츠로 배포하는 완전 자동화 시스템입니다.

- **블로그**: [trendhot.net](https://trendhot.net) (한국어 + 영어)
- **자동화 엔진**: n8n (3개 워크플로우, 총 381 노드)
- **AI 모델**: 기사 작성, 팩트체크, SNS 콘텐츠 생성에 활용

## 시스템 구성

### Workflow A - 뉴스 수집 및 기사 작성 (142 노드)
- RSS 피드 4개 (텐아시아, 스포츠경향, 매일경제 스타투데이, 뉴스컬처) 모니터링
- AI 기반 한국어/영어 기사 자동 작성
- 4단계 팩트체크 (CP4 품질 게이트)
- 이미지 출처 자동 추출 및 검증
- Telegram 원격 승인 요청

### Workflow B - 배포 및 SNS 발행 (99 노드)
- Telegram 승인 후 WordPress 자동 발행
- SNS별 최적화 콘텐츠 생성:
  - X (일본어)
  - Instagram (영어 카드뉴스 3-5장)
  - Threads (영어)
  - Facebook (영어)
  - Bluesky (영어)
- Buffer API를 통한 시차 스케줄링

### Workflow M - 수동 요청 (140 노드)
- Telegram `/name` 명령으로 특정 아티스트 기사 요청
- Workflow A 기반으로 수동 트리거 지원

## 기술 스택

| 기술 | 용도 |
|------|------|
| n8n | 워크플로우 자동화 엔진 |
| WordPress REST API | 블로그 CMS |
| Telegram Bot API | 원격 승인 및 수동 명령 |
| Buffer API | SNS 스케줄링 (2개 계정) |
| PostgreSQL | 클레임 추적, 디스패치 저널, 상태 관리 |
| AI 모델 연계 | 기사 작성, 팩트체크, SNS 콘텐츠 생성 |

## 소스 코드 구조

```
workflows/
  build_workflow_a.py      # Workflow A 빌드 스크립트 (이미지 크레딧, 팩트체크)
  build_workflow_b.py      # Workflow B 빌드 스크립트 (SNS 검증, 카드뉴스)
  build_workflow_m.py      # Workflow M 빌드 스크립트 (수동 요청)
  build_workflow_package.py # 전체 워크플로우 패키징
  image_credit.js          # 이미지 출처 자동 추출 로직

database/
  telegram_inbox.sql       # Telegram 인박스 테이블 마이그레이션
  dispatch_journal.sql     # 디스패치 저널 테이블 마이그레이션

data/
  artist_agency_registry.json  # 아티스트-소속사 매핑 레지스트리

docs/
  build_guides.py          # 운영 가이드 문서 자동 생성기
```

## 주요 특징

1. **완전 자동화**: RSS 수집부터 SNS 배포까지 사람 개입 최소화
2. **품질 관리**: CP4 팩트체크 게이트로 허위 정보 방지
3. **다국어 지원**: 한국어, 영어, 일본어 콘텐츠 자동 생성
4. **원격 운영**: Telegram을 통한 모바일 승인 및 수동 명령
5. **보안 설계**: 자격증명 분리, 멱등성 보장, 원자적 상태 관리

## 참고

- 보안을 위해 API 키, 토큰, 관리자 ID 등 민감 정보는 플레이스홀더로 대체되었습니다.
- 실제 운영에는 n8n 워크플로우 JSON 파일과 환경 설정이 필요합니다.
- 이 레포지토리는 핵심 빌드 로직과 데이터베이스 스키마만 포함합니다.
