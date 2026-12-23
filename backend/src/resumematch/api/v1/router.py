from fastapi import APIRouter

from resumematch.api.v1 import auth, corrections, jobs, matches, operations, resumes, skills


api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(resumes.router)
api_router.include_router(corrections.router)
api_router.include_router(skills.router)
api_router.include_router(jobs.router)
api_router.include_router(matches.router)
api_router.include_router(operations.router)

