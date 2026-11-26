# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""assistant-server's FastAPI app.

Two chat routes share the same turn logic but differ in delivery:
  * POST /chat        -- blocking, runs the LangGraph graph (graph.graph.assistant_graph)
                          end to end and returns the full reply in one response.
  * POST /chat/stream -- SSE, delegates to chat.sse.sse_chat, a manually
                          duplicated turn flow that token-streams the responder's
                          reply (see chat/sse.py's module docstring for why this
                          isn't just the graph run with streaming turned on).
"""

import logging
import warnings

import as_session_client as session_client
import as_trace
from as_config import HOST, PORT
from as_schemas import ChatRequest, ChatResponse
from cart.common import slim_product
from chat.common import (
    BLOCKED_TURN_PLACEHOLDER,
    IMAGE_TURN_PLACEHOLDER,
    load_convo,
    sanitize_for_log,
    save_convo,
    validate_chat_request,
)
from chat.sse import sse_chat
from fastapi import FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from graph.graph import assistant_graph
from graph.responder import select_cited_products

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("assistant-server")
warnings.filterwarnings("ignore", category=DeprecationWarning, module="langgraph")

SERVICE_NAME = "assistant-server"

app = FastAPI(title=SERVICE_NAME)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(exc.errors())})


@app.exception_handler(Exception)
async def unhandled_exception_handler(request, exc: Exception):
    log.exception("unhandled error")
    return JSONResponse(status_code=500, content={"detail": "internal server error"})


@app.get("/")
@app.get("/health")
def health():
    return {"service": SERVICE_NAME, "status": "ok"}


@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    validate_chat_request(req)
    trace = as_trace.start(req.session_id, req.message, has_image=bool(req.image))
    timings = as_trace.Timings()

    with timings.step("history"):
        history = await session_client.get_history(req.session_id)
    with timings.step("state"):
        convo = await load_convo(req.session_id)

    state = {
        "session_id": req.session_id,
        "history": history,
        "user_message": req.message,
        "image": req.image,
        "convo": convo,
        "cart": None,
        "trace": trace,
        "timings": timings,
        "route": "",
        "products": None,
        "response": "",
    }
    result = await assistant_graph.ainvoke(state)
    route = result["route"]

    # Persisted only after a successful reply -- a failed turn (LLM/graph
    # error) doesn't leave a half-written exchange in session-store. On an
    # INPUT-blocked turn (route=="safety", see safety_input_node), store a
    # placeholder instead of the raw message -- the transcript is replayed
    # back into later LLM prompts as `history`, so persisting the actual
    # blocked text would keep feeding it back in. An OUTPUT-blocked turn
    # (safety_output_node -- also sets safety_blocked, but leaves route
    # alone) means the customer's own message was fine; only the reply was
    # rolled back, so it's stored as-is, same as sse.py's OUTPUT BLOCKED path.
    with timings.step("persist"):
        stored_message = BLOCKED_TURN_PLACEHOLDER if route == "safety" else req.message or IMAGE_TURN_PLACEHOLDER
        await session_client.append_message(req.session_id, "user", stored_message)
        await session_client.append_message(req.session_id, "assistant", result["response"])

    products = result.get("products") or []
    cart = result.get("cart")
    # cart_node owns and returns the updated convo; other routes pass through
    # the loaded one. On a search turn we set last_shown here (where the
    # filtered `shown` set is known) and clear any pending question.
    convo_out = result.get("convo") or convo

    if route == "cart_action":
        shown: list[dict] = []  # cart turns render no new search cards
    else:
        shown = select_cited_products(result["response"], products)
        # result["products"] is None on a product_search turn that did NOT
        # actually search this turn -- either a preference clarifying
        # question (search_node returns products=None, response=the
        # question; see search/turn.py) or a degrade-to-chat failure.
        # Neither is a real result set: last_shown must stay whatever it
        # already was, and `pending` (the clarifying question's own state,
        # when that's the reason) must survive to the next turn, not be
        # wiped here.
        if route == "product_search" and result.get("products") is not None:
            convo_out["last_shown"] = [slim_product(p) for p in shown]
            convo_out["pending"] = None  # a new search abandons any pending question
        elif route == "bundle" and result.get("is_bundle"):
            # is_bundle is only True when bundle_node actually handed products
            # to the responder (a successful solve) -- NOT on its clarify /
            # over-budget / no-match dead ends, which shouldn't clobber
            # whatever was shown before this turn.
            convo_out["last_shown"] = [slim_product(p) for p in shown]
            convo_out["pending"] = None

    with timings.step("persist_state"):
        await save_convo(req.session_id, convo_out)

    # Always-on, content-free latency breakdown for bottleneck analysis.
    log.info("timing sid=%s %s", sanitize_for_log(req.session_id[:8]), timings.summary())
    if trace:
        trace.set_response(result["response"])
        trace.action(f"cards shown: {len(shown)} of {len(products)}")
        trace.set_timing(timings.summary())
        trace.emit()

    return {
        "session_id": req.session_id,
        "route": route,
        "response": result["response"],
        "products": shown,
        "cart": cart,
    }


@app.post("/chat/stream")
async def chat_stream(req: ChatRequest):
    validate_chat_request(req)
    return StreamingResponse(
        sse_chat(req.session_id, req.message, req.image),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=HOST, port=PORT)
