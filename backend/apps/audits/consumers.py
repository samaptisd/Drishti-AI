import json
import logging

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from .models import AuditSession

logger = logging.getLogger(__name__)


class AuditConsumer(AsyncJsonWebsocketConsumer):
    """Live audit channel.

    Client -> server messages:
      {"type": "voice", "text": "<transcript>"}   speech turn for the agent
      {"type": "frame", "image": "<base64 jpeg>"} camera frame for vision
      {"type": "ping"}

    Server -> client:
      {"type": "reply", "text": ...}              spoken reply transcript
      {"type": "agent", "actions": [...]}         tool calls executed
      {"type": "vision", "analysis": {...}}       frame analysis result
      {"type": "error", "message": ...}
    """

    async def connect(self):
        self.session_id = self.scope["url_route"]["kwargs"]["session_id"]
        self.user = self.scope.get("user")
        if not self.user or not self.user.is_authenticated:
            await self.close(code=4401)
            return
        try:
            self.session = await self._get_session()
        except AuditSession.DoesNotExist:
            await self.close(code=4404)
            return
        await self.accept()
        await self.send_json({
            "type": "ready",
            "session_id": self.session.pk,
            "po_number": self.session.po.po_number,
        })

    async def disconnect(self, code):
        pass

    async def receive_json(self, content, **kwargs):
        msg_type = content.get("type")
        try:
            if msg_type == "voice":
                await self.handle_voice(content.get("text", ""))
            elif msg_type == "frame":
                await self.handle_frame(content.get("image", ""))
            elif msg_type == "ping":
                await self.send_json({"type": "pong"})
            else:
                await self.send_json({"type": "error", "message": f"unknown type {msg_type}"})
        except Exception as exc:  # noqa: BLE001
            logger.exception("WS handler error")
            await self.send_json({"type": "error", "message": str(exc)})

    @database_sync_to_async
    def _get_session(self):
        from apps.accounts.models import Role

        qs = AuditSession.objects.select_related("po__supplier", "store")
        profile = getattr(self.user, "profile", None)
        if getattr(profile, "role", None) == Role.AUDITOR:
            qs = qs.filter(store_id=getattr(profile, "store_id", None))
        return qs.get(pk=self.session_id)

    async def handle_voice(self, text: str):
        if not text.strip():
            return
        result = await self._run_turn(text)
        await self.send_json({
            "type": "reply",
            "text": result["reply"],
            "actions": result["actions"],
        })

    @database_sync_to_async
    def _run_turn(self, text):
        from .services import gemini as gemini_service

        return gemini_service.run_agent_turn(self.session, self.user, text)

    async def handle_frame(self, image_b64: str):
        if not image_b64:
            return
        analysis = await self._analyze(image_b64)
        await self.send_json({"type": "vision", "analysis": analysis})

    @database_sync_to_async
    def _analyze(self, image_b64):
        from .services import gemini as gemini_service

        return gemini_service.analyze_frame(image_b64, language=self.session.language)
