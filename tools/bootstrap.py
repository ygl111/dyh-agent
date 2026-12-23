"""New Windows installs only. Demo data is generated here, never from another database."""
import hashlib
import sys
from argparse import Namespace
from pathlib import Path
from uuid import uuid4
from docx import Document
from sqlalchemy import select, make_url

from resumematch.cli import create_user
from resumematch.core.config import get_settings
from resumematch.core.security import DataProtector, verify_password
from resumematch.db.session import SessionLocal
from resumematch.models import (User, OrganizationMembership, Candidate, ResumeDocument,
    ResumeParseRun, ResumeTextBlock, ResumeProfile, Job, MatchRun)
from resumematch.schemas.jobs import JobCreate, JobRequirementsInput
from resumematch.schemas.profile import ResumeProfileSchema, SCHEMA_VERSION
from resumematch.services.documents.docx import DocxParser
from resumematch.services.jobs.service import create_job
from resumematch.services.llm.response_crypto import LLMResponseCipher
from resumematch.services.matching.engine import execute_match, ALGORITHM_VERSION
from resumematch.services.storage import LocalStorage


SAMPLES = [
    ("接口开发工程师", "库存同步平台", "设计库存同步接口与异步重试", ["Python","FastAPI","PostgreSQL","Redis","Docker"]),
    ("数据工程师", "仓储指标看板", "整理入库数据并生成日报", ["Python","PostgreSQL","SQL","Pandas"]),
    ("应用开发工程师", "知识库检索系统", "开发检索服务及文档预处理流程", ["Python","FastAPI","RAG","Docker"]),
    ("服务端开发工程师", "预约服务", "维护预约接口和缓存更新", ["Java","Spring Boot","Redis","PostgreSQL"]),
    ("后端实习生", "工单统计工具", "设计查询接口与测试用例", ["Python","FastAPI","SQLite"]),
]
EMAIL = "recruiter@example.com"
JOB = JobCreate(title="接口开发工程师", description="开发 Python 接口，维护服务的可靠性和交付流程。",
    responsibilities=["开发 API 并维护数据存储"],
    requirements=JobRequirementsInput(must_have_skills=["Python","FastAPI"],
        preferred_skills=["PostgreSQL","Redis","Docker"], project_requirements=["开发接口"],
        min_relevant_experience_years=2))


def build_sample(index, path, ids):
    title, project, description, stack = SAMPLES[index]
    name = f"合成候选人 {index+1:02d}"
    start = "2021" if index != 4 else "2024"
    lines = [name, "示例大学 · 软件工程 · 本科", "、".join(stack),
             f"虚构软件工作室 · {title} · {start} — 2025", f"项目名称：{project}", description]
    word = Document()
    for line in lines:
        word.add_paragraph(line)
    path.parent.mkdir(parents=True, exist_ok=True)
    word.save(path)
    parsed = DocxParser().parse(path)
    if [b.text for b in parsed.blocks] != lines:
        raise ValueError("Document evidence mismatch")
    def refs(*numbers):
        return [dict(block_id=ids[i], location=parsed.blocks[i].location_id, quote=lines[i]) for i in numbers]
    profile = ResumeProfileSchema.model_validate({
        "basic_information": {"name":{"value":name,"evidence":refs(0)}, "email":{}, "phone":{}},
        "education":[dict(school="示例大学", major="软件工程", degree="本科", evidence=refs(1))],
        "skills":[dict(name=skill, evidence=refs(2)) for skill in stack],
        "work_experience":[dict(company="虚构软件工作室",title=title,start_date=start,end_date="2025",evidence=refs(3))],
        "projects":[dict(name=project,description=description,tech_stack=[],evidence=refs(4,5))],
    })
    return parsed, profile


def seed(session, settings, org, user):
    storage = LocalStorage(settings)
    protect = DataProtector.from_settings(settings).encrypt_text
    job = session.scalar(select(Job).where(Job.organization_id == org, Job.title == JOB.title))
    if not job:
        job = create_job(session, org, user, JOB)
    for index in range(len(SAMPLES)):
        label = f"synthetic-{index+1:02d}"
        profile = session.scalar(select(ResumeProfile).filter_by(organization_id=org, provider="local-template", model=label))
        if not profile:
            doc_id = uuid4()
            key = storage.build_storage_key(org, doc_id, "docx")
            path = storage.resolve_key(key)
            ids = [uuid4() for _ in range(6)]
            parsed, data = build_sample(index, path, ids)
            candidate = Candidate(organization_id=org, created_by=user,
                display_name_enc=protect(data.basic_information.name.value))
            session.add(candidate)
            session.flush()
            session.add(ResumeDocument(id=doc_id,organization_id=org,candidate_id=candidate.id,
                original_filename_enc=protect(label+".docx"),storage_key=key,
                media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                extension=".docx",size_bytes=path.stat().st_size,sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                status="SUCCEEDED",uploaded_by=user))
            session.flush()
            parsed_run = ResumeParseRun(resume_document_id=doc_id,parser_version="docx-demo-v1",
                run_generation=1,status="SUCCEEDED",page_count=0,text_char_count=parsed.text_char_count)
            session.add(parsed_run)
            session.flush()
            for uid,block in zip(ids,parsed.blocks,strict=True):
                session.add(ResumeTextBlock(id=uid,parse_run_id=parsed_run.id,sequence_no=block.sequence_no,
                    location_id=block.location_id,block_type=block.block_type,text_enc=protect(block.text),
                    char_start=block.char_start,char_end=block.char_end,source=block.source,
                    content_hash=hashlib.sha256(block.text.encode()).hexdigest()))
            profile = ResumeProfile(organization_id=org,candidate_id=candidate.id,parse_run_id=parsed_run.id,
                version_no=1,source_type="RULE",schema_version=SCHEMA_VERSION,prompt_version="no-model",
                provider="local-template",model=label,profile_json=data.model_dump(mode="json"),
                validation_status="VALID",is_current=True,created_by=user)
            session.add(profile)
            session.flush()
        run = session.scalar(select(MatchRun).filter_by(resume_profile_id=profile.id,
            job_version_id=job.current_version_id,run_generation=1))
        if not run:
            run = MatchRun(organization_id=org,resume_profile_id=profile.id,job_version_id=job.current_version_id,
                algorithm_version=ALGORITHM_VERSION,run_generation=1,
                weights={"must_skills":.5,"preferred_skills":.2,"project_experience":.2,"work_experience":.1},
                status="PENDING",explanation_status="NEEDS_REVIEW",created_by=user)
            session.add(run)
            session.flush()
        execute_match(session,run.id,settings,None)
    print("Five local DOCX fixtures, evidence and rule-based reports ready.")


def main(mode):
    settings = get_settings()
    db = make_url(settings.database_url)
    if mode not in ("demo","live") or db.host != "postgres" or db.database != "share_"+mode:
        raise ValueError("Wrong installation database")
    if settings.llm_requests_enabled != (mode=="live"):
        raise ValueError("Unexpected model setting")
    LLMResponseCipher.from_file(settings.llm_response_encryption_key_file)
    if mode == "live":
        from resumematch.services.llm.cost_control import build_batch_budget_config
        from resumematch.services.llm.deepseek_tokenizer import DeepSeekV41Tokenizer
        build_batch_budget_config(settings)
        DeepSeekV41Tokenizer(settings.deepseek_tokenizer_path)
        if not settings.deepseek_api_key:
            raise ValueError("Missing DeepSeek credentials")
    password = sys.stdin.readline().strip()
    if len(password)<20:
        raise ValueError("Installation password missing")
    with SessionLocal() as session:
        user = session.scalar(select(User).filter_by(email_normalized=EMAIL))
        if not user:
            create_user(Namespace(email=EMAIL, password=password, organization="ResumeMatch "+mode, display_name="Recruiter"))
            user = session.scalar(select(User).filter_by(email_normalized=EMAIL))
        if not verify_password(password,user.password_hash):
            raise ValueError("Existing account credentials do not match")
        if mode=="demo":
            org = session.scalar(select(OrganizationMembership.organization_id).filter_by(user_id=user.id))
            if not (settings.storage_root/"demo-initialized").exists():
                seed(session,settings,org,user.id)
                (settings.storage_root/"demo-initialized").touch()


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Exception as exc:
        print("Initialization refused:", type(exc).__name__, file=sys.stderr)
        raise SystemExit(1) from None
