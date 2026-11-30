"""Run the same bounded SEC workflow with thread and process executors."""
import argparse
import asyncio
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import nullcontext
from datetime import timedelta
import hashlib
import multiprocessing as mp
import os
from pathlib import Path
import time
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from temporalio import activity
from temporalio.client import Client
from temporalio.worker import SharedStateManager, Worker

from common import ADDRESS, OUTPUT, PDF, SEC_SOURCES, ISSUER_SOURCES, write_json
from crawl_workflow import CrawlWorkflow

CONFIGS = {"threads-1": 1, "threads-2": 2, "processes-2": 2}
MAX_BYTES = 42 * 1024 * 1024


def require_host(url, domains):
    parsed = urlsplit(url)
    if (parsed.scheme, parsed.netloc) not in {("https", domain) for domain in domains}:
        raise ValueError("Only pinned public HTTPS hosts are allowed")


class SecRedirect(HTTPRedirectHandler):
    def __init__(self, domains):
        self.domains = domains

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        require_host(newurl, self.domains)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@activity.defn
def download_pdf(document: str, snapshot: str, profile: str) -> dict:
    if profile not in {"sec", "issuer"}:
        raise ValueError("Unknown source profile")
    sources = SEC_SOURCES if profile == "sec" else ISSUER_SOURCES
    domains = (("www.sec.gov", "sec.gov") if profile == "sec" else
               ("abc.xyz", "d18rn0p25nwr6d.cloudfront.net", "investor.atmeta.com"))
    if document not in sources or not snapshot.isalnum():
        raise ValueError("Unknown SEC source or invalid benchmark ID")
    url = sources[document]
    require_host(url, domains)
    folder = OUTPUT / "downloads" / snapshot
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{document}.pdf"
    part = out.with_suffix(f".{os.getpid()}.part")
    request = Request(url, headers={
        "User-Agent": os.getenv("SEC_USER_AGENT", "Local Temporal Document Benchmark"),
        "Accept": "application/pdf",
    })
    start = time.perf_counter()
    checksum = hashlib.sha256()
    count = 0
    try:
        with build_opener(SecRedirect(domains)).open(request, timeout=18) as response, part.open("wb") as file:
            require_host(response.geturl(), domains)
            prefix = response.read(5)
            if prefix != b"%PDF-":
                raise ValueError("SEC response did not contain PDF bytes")
            checksum.update(prefix)
            file.write(prefix)
            count = len(prefix)
            while block := response.read(128 * 1024):
                count += len(block)
                if count > MAX_BYTES:
                    raise ValueError("PDF exceeds the benchmark size limit")
                checksum.update(block)
                file.write(block)
        part.replace(out)
    except HTTPError as error:
        # Some urllib exceptions retain a live HTTP body, which spawn cannot pickle.
        status = error.code
        error.close()
        raise RuntimeError(f"{document}: HTTP {status} from {urlsplit(url).netloc}") from None
    except URLError as error:
        raise RuntimeError(f"{document}: {error.reason}") from None
    finally:
        part.unlink(missing_ok=True)
    return {"document": document, "url": url, "file": str(out.relative_to(OUTPUT)),
            "bytes": count, "sha256": checksum.hexdigest(),
            "seconds": round(time.perf_counter() - start, 5), "pid": os.getpid()}


@activity.defn
def publish_downloads(files: list[dict]) -> None:
    PDF.mkdir(parents=True, exist_ok=True)
    for entry in files:
        key = entry["document"]
        if key not in SEC_SOURCES and key not in ISSUER_SOURCES:
            raise ValueError("Unknown document to publish")
        source = (OUTPUT / entry["file"]).resolve()
        if not source.is_relative_to(OUTPUT / "downloads") or source.name != f"{key}.pdf":
            raise ValueError("Invalid download artifact")
        canonical = PDF / f"{key}.pdf"
        if not canonical.exists():
            try:
                canonical.hardlink_to(source)
            except FileExistsError:
                pass
        if hashlib.sha256(canonical.read_bytes()).hexdigest() != entry["sha256"]:
            raise RuntimeError(f"Source changed during the benchmark: {key}")


@activity.defn
def ensure_document_pdf(document: str, snapshot: str, profile: str) -> dict:
    """Reuse a validated canonical PDF, downloading and publishing only when absent."""
    canonical = PDF / f"{document}.pdf"
    if canonical.is_file():
        with canonical.open("rb") as stream:
            if stream.read(5) != b"%PDF-":
                raise ValueError(f"{canonical} is not a PDF")
        checksum = hashlib.sha256(canonical.read_bytes()).hexdigest()
        return {
            "document": document,
            "status": "reused",
            "file": str(canonical.relative_to(PDF.parent)),
            "bytes": canonical.stat().st_size,
            "sha256": checksum,
        }
    downloaded = download_pdf(document, snapshot, profile)
    publish_downloads([downloaded])
    return {**downloaded, "status": "downloaded"}


async def benchmark(configs, profile):
    client = await Client.connect(ADDRESS)
    reports = []
    for config in configs:
        slots = CONFIGS[config]
        token = uuid4().hex[:10]
        queue = f"sec-crawl-{config}-{token}"
        context = mp.get_context("spawn")
        with (context.Manager() if config.startswith("process") else nullcontext()) as manager:
            executor = (ProcessPoolExecutor(max_workers=slots, mp_context=context) if manager
                        else ThreadPoolExecutor(max_workers=slots))
            with executor:
                opts = {"shared_state_manager": SharedStateManager.create_from_multiprocessing(manager)} if manager else {}
                worker = Worker(client, task_queue=queue, workflows=[CrawlWorkflow],
                                activities=[download_pdf], activity_executor=executor,
                                max_concurrent_activities=slots, **opts)
                start = time.perf_counter()
                async with worker:
                    try:
                        files = await client.execute_workflow(
                            CrawlWorkflow.run, args=[token, profile], id=queue, task_queue=queue,
                            execution_timeout=timedelta(seconds=65),
                        )
                        report = {"workflow": queue, "config": config, "profile": profile, "slots": slots, "files": files,
                                  "seconds": round(time.perf_counter() - start, 5)}
                        publish_downloads(files)
                    except Exception as error:
                        cause = error
                        while cause.__cause__:
                            cause = cause.__cause__
                        report = {"workflow": queue, "config": config, "profile": profile, "slots": slots, "error": str(cause)}
                reports.append(report)
                write_json(OUTPUT / f"crawler-benchmark-{profile}.json", reports)
                print(report, flush=True)
        await asyncio.sleep(1.1)
    if any("error" in row for row in reports):
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configs", choices=list(CONFIGS), nargs="+", default=list(CONFIGS))
    parser.add_argument("--profile", choices=["sec", "issuer"], default="sec")
    arguments = parser.parse_args()
    selected = arguments.configs
    if len(selected) > len(CONFIGS) or len(set(selected)) != len(selected):
        parser.error("Use each configuration at most once per run")
    asyncio.run(benchmark(selected, arguments.profile))
