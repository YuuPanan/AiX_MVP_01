import json
from asyncio import timeout
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from time import monotonic
from typing import Annotated, Literal

import anyio
import httpx
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.types import Receive, Scope, Send

from .adapters.provider import ProviderConfig
from .db import engine
from .domain.usage import (
    Message, ProviderUsage, Reference, response_identifier, ReviewReason, USAGE_ID_HEADER, UsageView,
)
from .models import User
from .services.usage import settle_provider_call


MAX_STREAM_SECONDS = 45
MAX_STREAM_BYTES = 512_000
MAX_OUTPUT_CHARACTERS = 8000


class ProviderDelta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["assistant"] | None = None
    content: str | None = None


class ProviderStreamChoice(BaseModel):
    index: Annotated[int, Field(strict=True, ge=0, le=0)]
    delta: ProviderDelta
    finish_reason: Literal["stop", "length", "content_filter"] | None = None


class ProviderStreamChunk(BaseModel):
    id: Reference
    model: Reference
    choices: Annotated[list[ProviderStreamChoice], Field(max_length=1)]
    usage: ProviderUsage | None = None


@dataclass
class StreamProgress:
    started: float | None = None
    headers_ms: int | None = None
    first_content_ms: int | None = None
    header_id: str | None = None
    stream_id: str | None = None
    characters: int = 0
    finish_reason: str | None = None
    terminal_usage: ProviderUsage | None = None
    terminal_elapsed_ms: int | None = None
    finished_ms: int | None = None
    settled: bool = False

    def elapsed_ms(self) -> int | None:
        return None if self.started is None else int((monotonic() - self.started) * 1000)

    def consume(self, chunk: ProviderStreamChunk, config: ProviderConfig, max_tokens: int) -> str | None:
        if self.stream_id is None:
            self.stream_id = chunk.id
        if chunk.id != self.stream_id or chunk.model != config.model or self.terminal_usage is not None:
            raise ValueError("Unexpected provider stream frame")
        if chunk.usage is not None:
            if chunk.choices or not self.finish_reason or chunk.usage.completion_tokens > max_tokens:
                raise ValueError("Invalid terminal provider usage")
            self.terminal_usage = chunk.usage
            return None
        if len(chunk.choices) != 1 or self.finish_reason is not None:
            raise ValueError("Invalid provider stream sequence")
        choice = chunk.choices[0]
        self.finish_reason = choice.finish_reason
        content = choice.delta.content
        if content:
            self.characters += len(content)
            if self.characters > MAX_OUTPUT_CHARACTERS:
                raise ValueError("Provider stream output exceeds the limit")
            if self.first_content_ms is None:
                self.first_content_ms = self.elapsed_ms()
        return content


def unique_json_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Provider stream contained duplicate JSON fields")
    return result


async def data_frames(response: httpx.Response, deadline: float) -> AsyncIterator[bytes]:
    chunks = response.aiter_bytes().__aiter__()
    total = 0
    first_line = True
    remainder = b""
    data: list[bytes] = []
    while True:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError
        try:
            async with timeout(remaining):
                chunk = await anext(chunks)
        except StopAsyncIteration:
            return
        total += len(chunk)
        if total > MAX_STREAM_BYTES:
            raise ValueError("Provider stream exceeds the byte limit")
        *lines, remainder = (remainder + chunk).split(b"\n")
        for line in lines:
            if monotonic() > deadline:
                raise TimeoutError
            line = line.removesuffix(b"\r")
            if first_line:
                line = line.removeprefix(b"\xef\xbb\xbf")
                first_line = False
            if not line and data:
                yield b"\n".join(data)
                data.clear()
            elif line.startswith(b"data:"):
                data.append(line[5:].removeprefix(b" "))


def sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=True)}\n\n".encode("ascii")


class AccountingStreamResponse(StreamingResponse):
    def __init__(self, body: AsyncIterator[bytes], cleanup: Callable[[bool], Awaitable[None]], usage_id: str):
        super().__init__(body, media_type="text/event-stream",
                         headers={USAGE_ID_HEADER: usage_id, "Cache-Control": "no-store", "X-Accel-Buffering": "no"})
        self.cleanup = cleanup

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # Listen even when the ASGI server does not make a blocked read fail on client disconnect.
        disconnected = False
        try:
            async with anyio.create_task_group() as group:
                async def deliver() -> None:
                    nonlocal disconnected
                    try:
                        await self.stream_response(send)
                    except OSError:
                        disconnected = True
                    finally:
                        group.cancel_scope.cancel()

                group.start_soon(deliver)
                await self.listen_for_disconnect(receive)
                disconnected = True
                group.cancel_scope.cancel()
        finally:
            with anyio.CancelScope(shield=True):
                try:
                    await self.body_iterator.aclose()
                finally:
                    await self.cleanup(disconnected)


def streaming_chat(
    config: ProviderConfig, messages: list[Message], max_tokens: int, user_id: str, order_id: str, usage_id: str,
) -> AccountingStreamResponse:
    progress = StreamProgress()

    async def commit(reason: ReviewReason | None, elapsed_ms: int | None) -> UsageView:
        def save() -> UsageView:
            with Session(engine(), expire_on_commit=False) as db:
                row, _ = settle_provider_call(
                    db, db.get(User, user_id), order_id, usage_id, elapsed_ms=elapsed_ms,
                    response_id=progress.stream_id or progress.header_id, model=config.model,
                    usage=progress.terminal_usage if reason is None else None, reason=reason,
                    upstream_headers_ms=progress.headers_ms, first_content_ms=progress.first_content_ms,
                )
                return UsageView.model_validate(row, from_attributes=True)

        with anyio.CancelScope(shield=True):
            row = await run_in_threadpool(save)
            progress.settled = True
            return row

    async def body() -> AsyncIterator[bytes]:
        payload = {
            "model": config.model,
            "messages": [message.model_dump() for message in messages],
            "max_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        reason: ReviewReason = "INTERRUPTED"
        upstream = AsyncExitStack()
        try:
            client = await upstream.enter_async_context(httpx.AsyncClient(
                timeout=10, trust_env=False, follow_redirects=False,
            ))
            progress.started = monotonic()
            deadline = progress.started + MAX_STREAM_SECONDS
            async with timeout(MAX_STREAM_SECONDS):
                response = await upstream.enter_async_context(client.stream(
                    "POST", config.endpoint, json=payload,
                    headers={"Authorization": f"Bearer {config.key}", "Accept-Encoding": "identity"},
                ))
            progress.headers_ms = progress.elapsed_ms()
            progress.header_id = response_identifier(response.headers.get("X-Request-ID"))
            response.raise_for_status()
            mime = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            encoding = response.headers.get("Content-Encoding", "identity").strip().lower()
            if mime != "text/event-stream" or encoding != "identity":
                raise ValueError("Provider returned an invalid stream representation")
            async for data in data_frames(response, deadline):
                if data == b"[DONE]":
                    if not (progress.characters and progress.finish_reason and progress.terminal_usage is not None):
                        raise ValueError("Provider stream lacks terminal evidence")
                    progress.terminal_elapsed_ms = progress.elapsed_ms()
                    break
                chunk = ProviderStreamChunk.model_validate(
                    json.loads(data.decode("utf-8"), object_pairs_hook=unique_json_object),
                )
                content = progress.consume(chunk, config, max_tokens)
                if content:
                    yield sse("delta", {"content": content})
        except (TimeoutError, httpx.TimeoutException):
            reason = "TIMEOUT"
        except httpx.HTTPStatusError:
            reason = "UPSTREAM_ERROR"
        except httpx.HTTPError:
            reason = "INTERRUPTED" if progress.headers_ms is not None else "UPSTREAM_ERROR"
        except (ValueError, RecursionError):
            reason = "INVALID_RESPONSE"
        finally:
            progress.finished_ms = progress.elapsed_ms()
            with anyio.move_on_after(2, shield=True):
                try:
                    await upstream.aclose()
                except (httpx.HTTPError, OSError):
                    pass

        terminal = progress.terminal_elapsed_ms
        usage = await commit(None, terminal) if terminal is not None else await commit(reason, progress.finished_ms)
        if usage.status == "RECORDED":
            yield sse("done", {"usage": usage.model_dump(mode="json"), "finish_reason": progress.finish_reason})
        else:
            yield sse("review", {"usage": usage.model_dump(mode="json"), "reason": usage.review_reason or reason})

    async def cleanup(disconnected: bool) -> None:
        if not progress.settled:
            if progress.terminal_elapsed_ms is not None:
                await commit(None, progress.terminal_elapsed_ms)
            else:
                elapsed_ms = progress.finished_ms if progress.finished_ms is not None else progress.elapsed_ms()
                await commit("CLIENT_DISCONNECT" if disconnected else "INTERRUPTED", elapsed_ms)

    return AccountingStreamResponse(body(), cleanup, usage_id)
