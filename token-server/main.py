import asyncio
import os
import logging

from fastapi import FastAPI, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from livekit.api import AccessToken, VideoGrants, LiveKitAPI, CreateAgentDispatchRequest
from livekit.protocol.room import ListParticipantsRequest
import pynvml

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

LIVEKIT_URL = os.environ.get("LIVEKIT_URL", "ws://localhost:7880")
LIVEKIT_API_KEY = os.environ["LIVEKIT_API_KEY"]
LIVEKIT_API_SECRET = os.environ["LIVEKIT_API_SECRET"]

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*"],
)


async def _dispatch_agent(room: str) -> None:
    try:
        async with LiveKitAPI(
            url=LIVEKIT_URL,
            api_key=LIVEKIT_API_KEY,
            api_secret=LIVEKIT_API_SECRET,
        ) as lk:
            existing = await lk.agent_dispatch.list_dispatch(room)

            if existing:
                # An agent is truly active only when its dispatch has a matching
                # participant in the room. After a container rebuild the dispatch
                # stays JS_RUNNING but the participant disappears → stale dispatch.
                # State path: dispatch.state.jobs[*].state.participant_identity
                try:
                    resp = await lk.room.list_participants(
                        ListParticipantsRequest(room=room)
                    )
                    active_ids = {p.identity for p in resp.participants}
                except Exception:
                    active_ids = set()

                stale = []
                for d in existing:
                    jobs = list(d.state.jobs) if d.state else []
                    pids = {
                        j.state.participant_identity
                        for j in jobs
                        if j.state and j.state.participant_identity
                    }
                    if pids & active_ids:
                        log.info(
                            "Active agent %s in room %s (skipping dispatch)",
                            pids & active_ids,
                            room,
                        )
                        return
                    stale.append(d)

                for d in stale:
                    try:
                        await lk.agent_dispatch.delete_dispatch(d.id, room)
                        log.info("Deleted stale dispatch %s in room %s", d.id, room)
                    except Exception as ex:
                        log.warning("Failed to delete dispatch %s: %s", d.id, ex)

            await lk.agent_dispatch.create_dispatch(
                CreateAgentDispatchRequest(room=room, agent_name="")
            )
        log.info("Agent dispatched to room: %s", room)
    except Exception as e:
        log.warning("Agent dispatch skipped (room=%s): %s", room, e)


@app.get("/token")
async def get_token(room: str = "demo", identity: str = Query(...)):
    token = AccessToken(LIVEKIT_API_KEY, LIVEKIT_API_SECRET)
    token.with_identity(identity).with_name(identity)
    token.with_grants(VideoGrants(
        room_join=True,
        room=room,
        can_publish=True,
        can_subscribe=True,
        can_publish_data=True,
    ))
    jwt = token.to_jwt()
    if identity.startswith("user-"):
        asyncio.create_task(_dispatch_agent(room))
    return {"token": jwt}


@app.get("/gpu-status")
async def gpu_status():
    try:
        pynvml.nvmlInit()
        handle = pynvml.nvmlDeviceGetHandleByIndex(0)
        util = pynvml.nvmlDeviceGetUtilizationRates(handle)
        mem = pynvml.nvmlDeviceGetMemoryInfo(handle)
        temp = pynvml.nvmlDeviceGetTemperature(handle, pynvml.NVML_TEMPERATURE_GPU)
        name = pynvml.nvmlDeviceGetName(handle)
        pynvml.nvmlShutdown()
        if isinstance(name, bytes):
            name = name.decode("utf-8")
        return {
            "gpu": name,
            "utilization_pct": util.gpu,
            "memory_used_mb": mem.used // 1024 // 1024,
            "memory_total_mb": mem.total // 1024 // 1024,
            "temperature_c": temp,
        }
    except pynvml.NVMLError as e:
        raise HTTPException(status_code=503, detail=f"GPU unavailable: {e}")
