from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from dependencies.store_scope import require_super_admin
from . import desktop_outbox
from .home_proxy import forward_to_home
from .service import (
    check_status,
    delete_profile,
    delete_target,
    get_login_qr,
    get_send_log,
    get_state,
    launch_qr,
    list_chats,
    logout_profile,
    read_chat_messages,
    send_message,
    send_target_message,
    send_to_chat,
    sync_target_messages,
    update_settings,
    upsert_profile,
    upsert_target,
)


router = APIRouter(prefix="/api/whatsapp", tags=["WhatsApp"], dependencies=[Depends(forward_to_home)])


class WhatsAppSettingsPayload(BaseModel):
    browser_command: str = ""
    delivery_mode: str = "manual_browser"
    launch_wait_seconds: int = 15
    headless: bool = True
    manual_fallback: bool = False


class WhatsAppProfilePayload(BaseModel):
    profile_id: str | None = None
    profile_name: str
    owner_type: str = "store"
    owner_name: str = ""
    tenant_id: str = ""
    store_id: str = ""
    default_phone: str = ""
    notes: str = ""
    is_default: bool = False


class WhatsAppTextPayload(BaseModel):
    profile_id: str
    phone: str = ""
    message: str = ""


class WhatsAppTargetPayload(BaseModel):
    target_id: str | None = None
    profile_id: str
    target_kind: str = "contact"
    target_name: str
    target_ref: str
    can_send: bool = True
    can_read: bool = False
    is_active: bool = True
    notes: str = ""


class WhatsAppTargetSendPayload(BaseModel):
    target_id: str
    message: str = ""


class WhatsAppChatSendPayload(BaseModel):
    profile_id: str
    chat_name: str
    message: str = ""


@router.get("/state")
def read_whatsapp_state():
    return get_state()


@router.put("/settings")
def save_whatsapp_settings(payload: WhatsAppSettingsPayload, _: dict = Depends(require_super_admin)):
    return update_settings(
        payload.browser_command,
        payload.delivery_mode,
        payload.launch_wait_seconds,
        payload.headless,
        payload.manual_fallback,
    )


@router.post("/profiles")
def save_whatsapp_profile(payload: WhatsAppProfilePayload, _: dict = Depends(require_super_admin)):
    return upsert_profile(payload.model_dump())


@router.delete("/profiles/{profile_id}")
def remove_whatsapp_profile(profile_id: str, _: dict = Depends(require_super_admin)):
    return delete_profile(profile_id)


@router.post("/profiles/{profile_id}/launch")
def launch_whatsapp_qr(profile_id: str, _: dict = Depends(require_super_admin)):
    return launch_qr(profile_id)


@router.get("/profiles/{profile_id}/status")
def read_whatsapp_profile_status(profile_id: str, _: dict = Depends(require_super_admin)):
    return check_status(profile_id)


@router.get("/profiles/{profile_id}/qr")
def read_whatsapp_login_qr(profile_id: str, _: dict = Depends(require_super_admin)):
    return get_login_qr(profile_id)


@router.post("/profiles/{profile_id}/logout")
def logout_whatsapp_profile(profile_id: str, _: dict = Depends(require_super_admin)):
    return logout_profile(profile_id)


@router.post("/send/text")
def send_whatsapp_text(payload: WhatsAppTextPayload):
    return send_message(payload.profile_id, payload.phone, payload.message)


@router.post("/targets")
def save_whatsapp_target(payload: WhatsAppTargetPayload):
    return upsert_target(payload.model_dump())


@router.delete("/targets/{target_id}")
def remove_whatsapp_target(target_id: str):
    return delete_target(target_id)


@router.post("/targets/send")
def send_whatsapp_target(payload: WhatsAppTargetSendPayload):
    return send_target_message(payload.target_id, payload.message)


@router.post("/targets/{target_id}/sync")
def sync_whatsapp_target(target_id: str, limit: int = 20):
    return sync_target_messages(target_id, limit)


@router.get("/profiles/{profile_id}/chats")
async def read_whatsapp_chats(profile_id: str):
    # Scrapes the WhatsApp chat list (recent contacts + groups) for the picker.
    return await run_in_threadpool(list_chats, profile_id)


@router.post("/send/chat")
async def send_whatsapp_chat(payload: WhatsAppChatSendPayload):
    return await run_in_threadpool(send_to_chat, payload.profile_id, payload.chat_name, payload.message,
                                   desktop_fallback=True)


@router.post("/send/chat-file")
async def send_whatsapp_chat_file(
    profile_id: str = Form(...),
    chat_name: str = Form(...),
    message: str = Form(""),
    file: UploadFile = File(...),
):
    content = await file.read()
    return await run_in_threadpool(send_to_chat, profile_id, chat_name, message, file.filename, content,
                                   desktop_fallback=True)


class WhatsAppChatFile(BaseModel):
    name: str
    base64: str


class WhatsAppChatFilesPayload(BaseModel):
    profile_id: str
    chat_name: str
    message: str = ""
    files: list[WhatsAppChatFile] = []


@router.post("/send/chat-files")
async def send_whatsapp_chat_files(payload: WhatsAppChatFilesPayload):
    """Several files to one chat as ONE message (images go as photos). Used by
    the Stock Client when it sends through this server's WhatsApp profile.
    Zip files are refused -- send the files inside them."""
    import base64
    if any(f.name.lower().endswith(".zip") for f in payload.files):
        raise HTTPException(status_code=400, detail="Zip files are not sent on WhatsApp -- send the files inside it.")
    files = [(f.name, base64.b64decode(f.base64)) for f in payload.files]
    if len(files) == 1:
        return await run_in_threadpool(send_to_chat, payload.profile_id, payload.chat_name, payload.message, files[0][0], files[0][1],
                                       desktop_fallback=True)
    return await run_in_threadpool(send_to_chat, payload.profile_id, payload.chat_name, payload.message, None, None, files or None,
                                   desktop_fallback=True)


# ---- desktop outbox: sends HO's logged-out session handed to the super
# admin's Stock Client (desktop_outbox.py) ------------------------------------

class DesktopOutboxResult(BaseModel):
    status: str
    error: str | None = None


@router.get("/desktop-outbox/pending")
def desktop_outbox_pending(_: dict = Depends(require_super_admin)):
    return {"pending": desktop_outbox.pending()}


@router.post("/desktop-outbox/{outbox_id}/claim")
def desktop_outbox_claim(outbox_id: int, user: dict = Depends(require_super_admin)):
    item = desktop_outbox.claim(outbox_id, user.get("username") or "super admin")
    if item is None:
        raise HTTPException(status_code=409, detail="Already taken by another app.")
    return item


@router.get("/desktop-outbox/{outbox_id}/files/{file_no}")
def desktop_outbox_file(outbox_id: int, file_no: int, _: dict = Depends(require_super_admin)):
    found = desktop_outbox.file_content(outbox_id, file_no)
    if not found:
        raise HTTPException(status_code=404, detail="File not found.")
    name, content = found
    return Response(content, media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/desktop-outbox/{outbox_id}/result")
def desktop_outbox_result(outbox_id: int, payload: DesktopOutboxResult, user: dict = Depends(require_super_admin)):
    done = desktop_outbox.report(outbox_id, payload.status == "sent", payload.error, user.get("username") or "super admin")
    if done is None:
        raise HTTPException(status_code=404, detail="Outbox message not found.")
    return done


@router.get("/desktop-outbox")
def desktop_outbox_recent(days: int = 3, _: dict = Depends(require_super_admin)):
    return desktop_outbox.recent(days)


@router.get("/send-log")
def read_whatsapp_send_log(limit: int = 100):
    return get_send_log(limit)


@router.get("/chat-messages")
async def read_whatsapp_chat_messages(profile_id: str, chat_name: str, limit: int = 50):
    # Opens the chat by name and scrapes its history (desktop-WhatsApp-like).
    return await run_in_threadpool(read_chat_messages, profile_id, chat_name, limit)


@router.post("/send/file")
async def send_whatsapp_file(
    profile_id: str = Form(...),
    phone: str = Form(""),
    message: str = Form(""),
    file: UploadFile = File(...),
):
    content = await file.read()
    return await run_in_threadpool(send_message, profile_id, phone, message, file.filename, content)


@router.post("/targets/send-file")
async def send_whatsapp_target_file(
    target_id: str = Form(...),
    message: str = Form(""),
    file: UploadFile = File(...),
):
    content = await file.read()
    return await run_in_threadpool(send_target_message, target_id, message, file.filename, content)
