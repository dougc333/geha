import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from settings import settings

router=APIRouter(tags=["migration"])

@router.api_route("/legacy/{path:path}",methods=["GET","POST","PUT","PATCH","DELETE","OPTIONS"],include_in_schema=False)
async def legacy_gateway(path: str, request: Request) -> Response:
    headers={"origin":settings.legacy_url}
    if content_type:=request.headers.get("content-type"): headers["content-type"]=content_type
    try:
        upstream=await request.app.state.legacy.request(request.method,f"/{path}",params=request.query_params,content=await request.body(),headers=headers)
    except httpx.HTTPError as error: raise HTTPException(502,f"Legacy service unavailable: {error}") from error
    response_headers={key:value for key,value in upstream.headers.items() if key.lower() in {"content-type","cache-control","content-disposition"}}
    return Response(upstream.content,status_code=upstream.status_code,headers=response_headers)
