import asyncio
from datetime import timedelta
from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from common import SEC_SOURCES, ISSUER_SOURCES

@workflow.defn
class CrawlWorkflow:
    @workflow.run
    async def run(self, snapshot: str, profile: str, publish: bool = False) -> list[dict]:
        results = await asyncio.gather(*(
            workflow.execute_activity(
                "download_pdf", args=[document, snapshot, profile],
                start_to_close_timeout=timedelta(seconds=25),
                schedule_to_close_timeout=timedelta(seconds=45),
                result_type=dict, retry_policy=RetryPolicy(maximum_attempts=1),
            )
            for document in (SEC_SOURCES if profile == "sec" else ISSUER_SOURCES)
        ))
        if publish:
            await workflow.execute_activity(
                "publish_downloads", results, start_to_close_timeout=timedelta(seconds=30),
            )
        return results
