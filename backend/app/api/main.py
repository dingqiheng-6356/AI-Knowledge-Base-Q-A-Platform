"""FastAPI app (§6). Run: python -m uvicorn app.api.main:app --host 0.0.0.0 --port 8000"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError

from app.api.errors import (ApiError, api_error_handler,
                            validation_error_handler)
from app.api.routes import router

# "other issues": the frozen spec requires usable FastAPI interface docs.
# They only describe routes and schemas; no credentials are exposed here.
app = FastAPI(title="课程知识库问答平台 · Gate 2 API", version="2.0",
              description="学生端 RAG 后端接口（登录、课程/资料、对话、问答、引用、反馈）",
              docs_url="/docs", redoc_url="/redoc", openapi_url="/openapi.json")
app.add_exception_handler(ApiError, api_error_handler)
app.add_exception_handler(RequestValidationError, validation_error_handler)
app.include_router(router)
