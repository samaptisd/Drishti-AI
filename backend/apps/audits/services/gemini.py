"""Gemini integration: PO parsing, vision frame analysis, function-calling
agent loop, and (optional) Gemini Live API session bridging."""

import base64
import io
import json
import logging

from django.conf import settings

logger = logging.getLogger(__name__)

_client = None


def get_client():
    global _client
    if _client is None:
        from google import genai

        _client = genai.Client(api_key=settings.GEMINI_API_KEY)
    return _client


def gemini_available():
    return bool(settings.GEMINI_API_KEY)


def _is_transient(exc) -> bool:
    """503 UNAVAILABLE / 429 rate-limit style errors worth retrying."""
    s = str(exc)
    return "503" in s or "UNAVAILABLE" in s or "429" in s or "RESOURCE_EXHAUSTED" in s


def generate_with_retry(client, model: str, contents, config=None, attempts: int = 3):
    """Call generate_content with retries + model fallback on transient errors."""
    import time

    last_exc = None
    models = [model]
    fb = getattr(settings, "GEMINI_MODEL_FALLBACK", "")
    if fb and fb != model:
        models.append(fb)
    for m in models:
        for i in range(attempts):
            try:
                return client.models.generate_content(
                    model=m, contents=contents, config=config
                )
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if not _is_transient(exc) or i == attempts - 1:
                    break
                time.sleep(1.5 * (i + 1))
    raise last_exc


def _extract_pdf_text(file_bytes: bytes) -> str:
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(file_bytes))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception as exc:  # noqa: BLE001
        logger.warning("PDF text extraction failed: %s", exc)
        return ""


PO_PARSE_PROMPT = """You are parsing a purchase order (PO) document for a retail/warehouse audit system.
Extract and return ONLY a JSON object with this shape:
{
  "po_number": "string",
  "supplier": {"name": "string", "phone": "string", "email": "string", "address": "string"},
  "items": [
    {
      "sku_code": "string",
      "name": "string",
      "expected_qty": int,
      "unit": "string",
      "expected_exp": "MM/YYYY or empty",
      "min_shelf_life_days": int or null
    }
  ],
  "notes": "string"
}
If a field is unknown, use empty string / null / 0. Do not invent quantities."""


def parse_purchase_order(file_obj, filename: str, content_type: str) -> dict:
    """Send the uploaded PO file to Gemini and return parsed JSON."""
    file_bytes = file_obj.read()
    file_obj.seek(0)
    raw_text = _extract_pdf_text(file_bytes) if content_type == "application/pdf" else ""

    if not gemini_available():
        # Demo fallback: deterministic stub so the UI works without an API key.
        return _stub_parse(filename, raw_text)

    from google.genai import types

    client = get_client()
    parts = []
    if raw_text:
        parts.append(f"Extracted PDF text:\n{raw_text[:12000]}")
    parts.append(PO_PARSE_PROMPT)

    contents = [types.Part.from_text(text="\n\n".join(parts))]
    # Also attach the file itself so Gemini can read scanned/image POs.
    try:
        contents.insert(
            0,
            types.Part.from_bytes(data=file_bytes, mime_type=content_type or "application/octet-stream"),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not attach file to Gemini request: %s", exc)

    resp = generate_with_retry(client, settings.GEMINI_MODEL, contents)
    text = resp.text or "{}"
    return _coerce_json(text)


def _coerce_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end != -1:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                pass
    return {}


def _stub_parse(filename: str, raw_text: str) -> dict:
    """Offline demo parse — creates a plausible PO so the flow is testable."""
    name = filename.rsplit(".", 1)[0].upper().replace("-", " ") or "PO-DEMO"
    return {
        "po_number": name,
        "supplier": {
            "name": "Shree Ganesh Distributors",
            "phone": "+919876543210",
            "email": "orders@ganeshdist.example",
            "address": "",
        },
        "items": [
            {"sku_code": "SKU-402", "name": "Basmati Rice 5kg", "expected_qty": 24, "unit": "units", "expected_exp": "08/2027", "min_shelf_life_days": 90},
            {"sku_code": "SKU-109", "name": "Mustard Oil 1L", "expected_qty": 12, "unit": "units", "expected_exp": "12/2026", "min_shelf_life_days": 90},
        ],
        "notes": "DEMO MODE — set GEMINI_API_KEY for real PO parsing.",
    }


FRAME_ANALYSIS_PROMPT = """You are auditing a shelf/warehouse photo frame from a live camera feed.
Return ONLY JSON:
{
  "items_seen": [{"sku_hint": "string", "qty_estimate": int, "condition": "ok|damaged|near_expiry", "notes": "string"}],
  "anomalies": [{"type": "damaged|near_expiry|short|other", "severity": "low|medium|high", "description": "string"}],
  "spoken_summary": "short sentence to speak to the worker, e.g. '24 packets of rice counted, one box is crushed'"
}
If nothing notable, return empty arrays and a brief spoken_summary."""


def analyze_frame(jpeg_b64: str, po_context: dict | None = None, language: str = "en") -> dict:
    """Vision pass over one camera frame (1 FPS)."""
    if not gemini_available():
        return {
            "items_seen": [],
            "anomalies": [],
            "spoken_summary": "Demo mode: frame received (set GEMINI_API_KEY for live vision).",
        }
    from google.genai import types

    client = get_client()
    context = ""
    if po_context:
        context = "\nPurchase order context:\n" + json.dumps(po_context)[:4000]
    lang = LANG_NAMES.get(language, "English")
    contents = [
        types.Part.from_text(
            text=FRAME_ANALYSIS_PROMPT
            + context
            + f"\nWrite spoken_summary in {lang}, under 20 words."
        ),
        types.Part.from_bytes(
            data=base64.b64decode(jpeg_b64), mime_type="image/jpeg"
        ),
    ]
    resp = generate_with_retry(client, settings.GEMINI_MODEL, contents)
    return _coerce_json(resp.text or "{}")


# ---------------------------------------------------------------------------
# Function-calling agent loop (PERCEIVE -> REASON -> ACT -> REPORT)
# ---------------------------------------------------------------------------

TOOL_DECLARATIONS = [
    {
        "name": "log_inventory_item",
        "description": "Record or update the counted quantity of an SKU in the current audit session.",
        "parameters": {
            "type": "object",
            "properties": {
                "sku_code": {"type": "string"},
                "qty_verified": {"type": "integer"},
                "qty_damaged": {"type": "integer"},
                "qty_missing": {"type": "integer"},
                "batch": {"type": "string"},
                "expiry": {"type": "string"},
            },
            "required": ["sku_code"],
        },
    },
    {
        "name": "flag_anomaly",
        "description": "Flag a damaged, near-expiry or missing-goods anomaly with optional photo proof.",
        "parameters": {
            "type": "object",
            "properties": {
                "sku_code": {"type": "string"},
                "anomaly_type": {"type": "string", "enum": ["damaged", "near_expiry", "short", "other"]},
                "severity": {"type": "string", "enum": ["low", "medium", "high"]},
                "description": {"type": "string"},
            },
            "required": ["anomaly_type", "description"],
        },
    },
    {
        "name": "draft_supplier_claim",
        "description": "Draft a supplier claim for damaged or missing goods. Does NOT send it — the worker must confirm by voice.",
        "parameters": {
            "type": "object",
            "properties": {
                "amount": {"type": "number"},
                "recipient_name": {"type": "string"},
                "recipient_phone": {"type": "string"},
                "summary": {"type": "string"},
            },
            "required": ["amount"],
        },
    },
    {
        "name": "get_audit_status",
        "description": "Return the current session tally: items verified, flagged, missing vs the PO.",
        "parameters": {"type": "object", "properties": {}},
    },
]

SYSTEM_PROMPT = """You are Drishti, a real-time supply-chain auditor inside a phone browser.
The worker speaks Hindi/Hinglish/Bengali/Tamil/English. Keep spoken replies short
(under 20 words), natural, and in the worker's language style.

Rules:
- Call tools silently when the worker reports counts, defects, or corrections.
- Proactively interrupt when something looks wrong ("Ruko! That box is crushed").
- Never send supplier claims automatically — always draft first and ask for voice confirmation.
- PO items and expected quantities are provided in the session context."""

LANG_NAMES = {
    "en": "English",
    "hinglish": "Hinglish (Hindi-English code-switched)",
    "hi": "Hindi",
    "bn": "Bengali",
    "ta": "Tamil",
}


def _system_prompt_for(session) -> str:
    code = getattr(session, "language", "en")
    lang = LANG_NAMES.get(code, "English")
    if code == "hinglish":
        rule = "Reply in natural Hinglish — Hindi-English code-switched, as workers speak."
    elif code == "en":
        rule = "Reply entirely in English."
    else:
        rule = f"Reply entirely in {lang} using its native script. Do not use English except SKU codes and numbers."
    return SYSTEM_PROMPT + f"\n\nThe worker's selected language is {lang}. {rule} Keep it under 20 words."


def run_agent_turn(session, user, user_text: str) -> dict:
    """One turn of the perceive-reason-act-report loop.

    Returns {"reply": str, "actions": [...], "tool_events": [...]}.
    """
    from apps.audits.services import tools as tool_exec

    if not gemini_available():
        return _demo_turn(session, user_text)

    from google.genai import types

    client = get_client()
    tools = [types.Tool(function_declarations=[
        types.FunctionDeclaration(
            name=t["name"],
            description=t["description"],
            parameters=t["parameters"],
        )
        for t in TOOL_DECLARATIONS
    ])]

    contents = [
        types.Content(
            role="user",
            parts=[types.Part.from_text(text=_build_context(session) + "\nWorker says: " + user_text)],
        )
    ]
    actions, spoken = [], ""

    for _ in range(4):  # bounded tool-call loop
        resp = generate_with_retry(
            client,
            settings.GEMINI_MODEL,
            contents,
            config=types.GenerateContentConfig(
                system_instruction=_system_prompt_for(session),
                tools=tools,
            ),
        )
        if resp.function_calls:
            fc = resp.function_calls[0]
            result = tool_exec.execute(session, user, fc.name, dict(fc.args or {}))
            actions.append({"tool": fc.name, "args": dict(fc.args or {}), "result": result})
            contents.append(types.Content(role="model", parts=resp.candidates[0].content.parts))
            contents.append(
                types.Content(
                    role="user",
                    parts=[
                        types.Part.from_function_response(
                            name=fc.name,
                            response={"result": json.dumps(result, default=str)},
                        )
                    ],
                )
            )
            continue
        spoken = resp.text or ""
        break

    return {"reply": spoken, "actions": actions}


def _build_context(session) -> str:
    items = session.scanned_items.select_related("po_item").all()
    po_items = session.po.items.all()
    expected = {i.sku_code: i.expected_qty for i in po_items}
    tally = {
        i.sku_code: {
            "name": i.name,
            "expected": expected.get(i.sku_code, 0),
            "verified": i.qty_verified,
            "damaged": i.qty_damaged,
            "missing": i.qty_missing,
        }
        for i in items
    }
    return "SESSION CONTEXT (JSON):\n" + json.dumps(tally, default=str)


_DEMO_REPLY = {
    "en": {
        "ok": "Okay, noted. {qty} units of {sku} verified.",
        "defect": "Stop! Defect flagged and photo proof requested.",
        "default": "Okay, noted. (Demo mode — set GEMINI_API_KEY for real AI replies.)",
    },
    "hinglish": {
        "ok": "Theek hai, noted. {qty} units {sku} verify ho gaye.",
        "defect": "Ruko! Defect flag kar diya, photo proof le raha hoon.",
        "default": "Theek hai, noted. (Demo mode)",
    },
    "hi": {
        "ok": "ठीक है, नोट कर लिया। {qty} यूनिट {sku} सत्यापित।",
        "defect": "रुको! दोष चिह्नित किया, फोटो सबूत लिया जा रहा है।",
        "default": "ठीक है, नोट कर लिया। (डेमो मोड)",
    },
    "bn": {
        "ok": "ঠিক আছে, নোট করে নিলাম। {qty} ইউনিট {sku} যাচাই হয়েছে।",
        "defect": "থামো! ত্রুটি চিহ্নিত করা হয়েছে, ফটো প্রমাণ নেওয়া হচ্ছে।",
        "default": "ঠিক আছে, নোট করে নিলাম। (ডেমো মোড)",
    },
    "ta": {
        "ok": "சரி, பதிவு செய்தேன். {qty} யூனிட்கள் {sku} சரிபார்க்கப்பட்டன.",
        "defect": "நிறுத்து! குறை கண்டறியப்பட்டது, புகைப்பட ஆதாரம் எடுக்கப்படுகிறது.",
        "default": "சரி, பதிவு செய்தேன். (டெமோ முறை)",
    },
}


def _demo_turn(session, user_text: str) -> dict:
    """Offline demo agent: parses simple count commands like '24 rice ok'."""
    from apps.audits.services import tools as tool_exec

    import re

    lang = getattr(session, "language", "en")
    rep = _DEMO_REPLY.get(lang, _DEMO_REPLY["en"])

    actions = []
    text = user_text.lower()
    m = re.search(r"(\d+)\s*(?:x|packets?|units?|boxes?|crates?)?\s*([a-z0-9\- ]+)", text)
    reply = rep["default"]
    if m:
        qty = int(m.group(1))
        sku_hint = m.group(2).strip().split()[0] if m.group(2).strip() else ""
        sku = _match_sku(session, sku_hint) or sku_hint.upper() or "SKU-UNKNOWN"
        result = tool_exec.execute(
            session, None, "log_inventory_item",
            {"sku_code": sku, "qty_verified": qty},
        )
        actions.append({"tool": "log_inventory_item", "args": {"sku_code": sku, "qty_verified": qty}, "result": result})
        reply = rep["ok"].format(qty=qty, sku=sku)
    if "damaged" in text or "broken" in text or "crushed" in text:
        result = tool_exec.execute(
            session, None, "flag_anomaly",
            {"anomaly_type": "damaged", "severity": "high", "description": user_text[:200]},
        )
        actions.append({"tool": "flag_anomaly", "args": {"anomaly_type": "damaged"}, "result": result})
        reply = rep["defect"]
    return {"reply": reply, "actions": actions}


def _match_sku(session, hint: str) -> str | None:
    hint = (hint or "").lower()
    for item in session.po.items.all():
        if hint and (hint in item.name.lower() or hint in item.sku_code.lower()):
            return item.sku_code
    return None
