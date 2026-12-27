import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.client import Client
from temporalio.worker import Worker
from temporalio.envconfig import ClientConfig


@dataclass
class ComposeGreetingInput:
    greeting: str
    name: str



@activity.defn
def compose_greeting(input: ComposeGreetingInput) -> str:
    return f"{input.greeting}, {input.name}!"

@workflow.defn
class HelloWorkflow:
    @workflow.run
    async def run(self, name: str) -> str:
        # Call the activity
        return await workflow.execute_activity(
            compose_greeting,
            ComposeGreetingInput(greeting="Hello", name=name),
            start_to_close_timeout=timedelta(seconds=5),
        )

async def main():
    # Create a client to the Temporal server
    config =  ClientConfig.load_client_connect_config()
    config.setdefault("target_host", "localhost:7253")
    
    
    client = await Client.connect(**config)

    # Create a worker that hosts both the workflow and activity
    async with Worker(
        client,
        task_queue="hello-activity-task-queue",
        workflows=[HelloWorkflow],
        activities=[compose_greeting],
        activity_executor=ThreadPoolExecutor(max_workers=4),
    ):
        # Start a workflow execution
        result = await client.execute_workflow(
            HelloWorkflow.run,
            "Temporal",
            id="hello-workflow-id",
            task_queue="hello-activity-task-queue",
        )
        print(f"Workflow result: {result}")

if __name__ == "__main__":
    asyncio.run(main())