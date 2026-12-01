from contextlib import asynccontextmanager
from datetime import datetime, timezone
import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from api.gateway import router as gateway_router
from api.health import router as health_router
from api.reviews import router as reviews_router
from settings import settings

@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.started_at=datetime.now(timezone.utc)
    app.state.legacy=httpx.AsyncClient(base_url=settings.legacy_url,timeout=120.0)
    yield
    await app.state.legacy.aclose()

app=FastAPI(title="temporal_crawler2 API",version="0.1.0",lifespan=lifespan)
app.include_router(health_router); app.include_router(reviews_router); app.include_router(gateway_router)

@app.get("/",include_in_schema=False)
def root()->RedirectResponse: return RedirectResponse("/table-figure-review")

def ui_index()->FileResponse:
    index=settings.ui_dist/"index.html"
    if not index.is_file(): raise HTTPException(503,"Run npm run build in temporal_crawler2/ui")
    return FileResponse(index,headers={"Cache-Control":"no-store"})

#brittle how do we add code to each of these routes without repeating ourselves?  maybe a decorator that wraps the function and adds the route?  or a custom APIRouter subclass that does this automatically for all routes?
@app.get("/verify", include_in_schema=False)
def verification_page() -> FileResponse:
    return ui_index()


@app.get("/compare", include_in_schema=False)
def parser_comparison_page() -> FileResponse:
    return ui_index()


@app.get("/table-figure-review", include_in_schema=False)
def table_figure_review_page() -> FileResponse:
    return ui_index()


@app.get("/chunkingreview", include_in_schema=False)
def chunking_review_page() -> FileResponse:
    return ui_index()


@app.get("/durableworkflow", include_in_schema=False)
def durable_workflow_page() -> FileResponse:
    return ui_index()


@app.get("/contextassy", include_in_schema=False)
def context_assembly_page() -> FileResponse:
    return ui_index()

#/Users/dc/geha/temporal_crawler2/src/settings.py 
# def ui_dist(self) -> Path: return self.root / "ui" / "dist" stupid LLM using more tokens than necessary
if (settings.ui_dist/"assets").is_dir(): app.mount("/assets",StaticFiles(directory=settings.ui_dist/"assets"),name="ui-assets")

@app.get("/artifacts/{artifact:path}",include_in_schema=False)
def artifact(artifact: str)->FileResponse:
    candidate=(settings.output/artifact).resolve()
    if not candidate.is_relative_to(settings.output) or not candidate.is_file(): raise HTTPException(404)
    return FileResponse(candidate,headers={"Cache-Control":"no-cache"})
