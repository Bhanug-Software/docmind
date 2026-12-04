import os
import httpx
import chainlit as cl
from src.docmind.utils.logger import logger


FASTAPI_URL = os.getenv("FASTAPI_URL", "http://localhost:8080")


async def call_api(path: str, timeout: int, error_message: str, **kwargs) -> dict | None:
    """POST to the API. On failure, show the user a clear message and return None."""
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(f"{FASTAPI_URL}{path}", **kwargs)
            response.raise_for_status()
            return response.json()
    except httpx.TimeoutException:
        logger.error(f"{path} timed out after {timeout}s")
        error_message = "This is taking too long. Please try again."
    except httpx.HTTPStatusError as e:
        logger.error(f"{path} failed: {e.response.status_code} {e.response.text[:200]}")
        if e.response.status_code == 400:
            error_message = e.response.json()["detail"]
    except httpx.RequestError as e:
        logger.error(f"{path} could not reach the API: {e!r}")
        error_message = "Cannot reach the DocMind server. Please try again in a minute."

    await cl.Message(content=error_message).send()
    return None


@cl.on_chat_start
async def start():
    await cl.Message(
        content="Welcome to **DocMind**! Upload a PDF document and I will answer your questions about it."
    ).send()

    files = await cl.AskFileMessage(
        content="Please upload a PDF to get started.",
        accept=["application/pdf"],
        max_size_mb=20,
    ).send()

    if not files:
        await cl.Message(content="No file was uploaded in time. Please refresh the page to try again.").send()
        return

    file = files[0]

    await cl.Message(content=f"Processing **{file.name}**...").send()

    with open(file.path, "rb") as f:
        result = await call_api(
            "/ingest",
            timeout=300,
            error_message="Could not process this PDF. It may be damaged or scanned. Please refresh the page and try another one.",
            files={"file": (file.name, f, "application/pdf")},
        )

    if result is None:
        return

    logger.info(f"Ingest response: {result}")

    cl.user_session.set("document_name", result["document_name"])

    await cl.Message(
        content=f"**{result['document_name']}** is ready. {result['chunks']} chunks indexed.\n\nAsk me anything about the document."
    ).send()


@cl.on_message
async def main(message: cl.Message):
    document_name = cl.user_session.get("document_name")

    if not document_name:
        await cl.Message(content="Please upload a document first by refreshing the page.").send()
        return

    await cl.Message(content="Searching the document...").send()

    result = await call_api(
        "/ask",
        timeout=120,
        error_message="Something went wrong while answering. Please try again.",
        json={"question": message.content},
    )

    if result is None:
        return

    answer = result["answer"]
    chunks_used = result["chunks_used"]
    retries = result["retries"]

    if chunks_used > 0:
        source_line = f"\n\n---\n*{chunks_used} chunks retrieved from **{document_name}** | Retries: {retries}*"
    else:
        source_line = f"\n\n---\n*No relevant chunks found in **{document_name}***"

    await cl.Message(content=answer + source_line).send()
