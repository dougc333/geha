from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Literal
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from settings import settings

router = APIRouter(prefix="/api/reviews", tags=["reviews"])

class Box(BaseModel):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    kind: Literal["table","figure"]
    bbox: tuple[float,float,float,float]
    evidence: str = Field(default="manual", max_length=120)

class ReviewUpdate(BaseModel):
    revision: int = Field(ge=0)
    boxes: list[Box] = Field(max_length=80)

def read_json(path: Path) -> dict: return json.loads(path.read_text())

def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded=json.dumps(payload,indent=2,ensure_ascii=False)+"\n"
    temporary=path.with_name(f".{path.name}.{sha256(encoded.encode()).hexdigest()[:12]}.tmp")
    temporary.write_text(encoded); temporary.replace(path)

def page_folder(document: str, page: int) -> Path:
    if not re.fullmatch(r"[a-z0-9-]+",document) or page<1: raise HTTPException(404,"Unknown page")
    folder=settings.output/document/"pages"/f"page-{page:04d}"
    if not (folder/"detected.json").is_file(): raise HTTPException(404,"Page detection is not available")
    return folder

def state(folder: Path) -> tuple[dict,dict]:
    detected=read_json(folder/"detected.json"); review_path=folder/"review.json"
    review=read_json(review_path) if review_path.is_file() else {"revision":0,"boxes":detected.get("boxes",[]),"approved":False}
    return detected,review

@router.get("/documents")
def documents() -> list[dict]:
    rows=[]
    for manifest in sorted(settings.output.glob("*/detection.json")):
        document=manifest.parent.name; detection=read_json(manifest); pages=[]
        for file in sorted((manifest.parent/"pages").glob("page-*/detected.json")):
            detected,review=state(file.parent)
            pages.append({"page":detected["page"],"width":detected["width"],"height":detected["height"],"boxes":len(review["boxes"]),"approved":review["approved"]})
        rows.append({"id":document,"title":detection.get("title",document),"pages":detection.get("pages",len(pages)),"page_summaries":pages})
    return rows

@router.get("/documents/{document}/pages/{page}")
def page_state(document: str, page: int) -> dict:
    folder=page_folder(document,page); detected,review=state(folder)
    return {**detected,**review,"source":str((folder/"source.png").relative_to(settings.output))}

@router.post("/documents/{document}/pages/{page}/{action}")
def save_review(document: str,page: int,action: Literal["save","approve"],update: ReviewUpdate) -> dict:
    folder=page_folder(document,page); detected,current=state(folder)
    if update.revision!=current["revision"]: raise HTTPException(409,"This review changed. Reload before editing.")
    boxes=[box.model_dump(mode="json")|{"detector":"Manual"} for box in update.boxes]
    if len({box["id"] for box in boxes})!=len(boxes): raise HTTPException(422,"Duplicate box IDs")
    for box in boxes:
        left,top,right,bottom=box["bbox"]
        if not (0<=left<right<=detected["width"] and 0<=top<bottom<=detected["height"]): raise HTTPException(422,"Every box must fit on the source page")
    result={"revision":current["revision"]+1,"boxes":boxes,"approved":action=="approve"}
    write_json(folder/"review.json",result)
    if result["approved"]: write_json(folder/"approvals"/f"{result['revision']}.json",result)
    return result

@router.get("/documents/{document}/source")
def source_pdf(document: str) -> FileResponse:
    candidates=[settings.pdf/f"{document}.pdf",settings.pdf/document/f"{document}.pdf"]
    source=next((path for path in candidates if path.is_file()),None)
    if source is None: raise HTTPException(404,"Source PDF is not available")
    return FileResponse(source,media_type="application/pdf")
