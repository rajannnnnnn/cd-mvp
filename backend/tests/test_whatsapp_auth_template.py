"""A sign-in code goes out as Meta's authentication template: the code in the body AND in the "Copy code" button (Meta refuses it otherwise)."""
import json
import uuid

import httpx

from salesai.modules.channels.base import NumberRef
from salesai.modules.channels.whatsapp import CloudApiChannel

REF = NumberRef(id=uuid.uuid4(), business_id=uuid.uuid4(), channel="whatsapp_cloud", phone_number_id="1098", display_phone="+15550001", access_token="t")


def _channel(seen: list[dict]) -> CloudApiChannel:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"messages": [{"id": "wamid.TEST"}]})
    return CloudApiChannel("https://graph.facebook.com", "v21.0", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def test_the_sign_in_code_fills_the_copy_code_button_too():
    seen: list[dict] = []
    await _channel(seen).send_template(REF, "919876543210", "otp_login", "en", ["482913"])
    comp = seen[0]["template"]["components"]
    assert comp[0] == {"type": "body", "parameters": [{"type": "text", "text": "482913"}]}
    assert comp[1] == {"type": "button", "sub_type": "url", "index": "0", "parameters": [{"type": "text", "text": "482913"}]}


async def test_other_templates_have_no_button():
    seen: list[dict] = []
    await _channel(seen).send_template(REF, "919876543210", "handoff_alert", "en", ["Shop", "x", "y"])
    assert [c["type"] for c in seen[0]["template"]["components"]] == ["body"]
