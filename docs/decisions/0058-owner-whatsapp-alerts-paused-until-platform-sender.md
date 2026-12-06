# 0058 Owner WhatsApp alerts are paused until they leave from the platform's own sender

**Status:** accepted · 2026-12-03 · founder: "these messages are from the app number, same as the one that sends the OTP, right? not the self number, or else remove this feature ... remember this for later, but remove now"

## Context
The alerts "a customer needs you", "new deal captured" and "plan nearly used" are sent by the gateway's owner sender (`OwnerSender`). It picks the shop's own first connected WhatsApp number as the sender, and the recipient is the owner's login phone. With coexistence these are usually the same number, so the alert is a message from a number to itself: Meta does not deliver those, and the simulator shows them in the wrong chat. Only when the shop has no connected number does the sender fall back to the platform's own sender (the number that sends sign-in codes).

## Decision
`OWNER_WA_ALERTS` (default **false**) switches those three alert purposes off at the point where they are queued (`OwnerLoop.send_to_owner`): handoffs, deals and usage warnings are still recorded and shown in the dashboard, and nothing is sent to the owner's WhatsApp. Sign-in codes, the owner chat (stop/start, answers), setup and the disconnection alert are untouched (a disconnected shop number already sends from the platform's sender). The code, the templates and the tests stay; the test world turns the setting on so the path remains covered, and one test pins the default.

## To bring it back
Send these alerts from the platform's sender (`ChannelRegistry.platform_sender()`) in `OwnerSender` instead of the shop's own number, for every purpose that is an alert to the owner (and the owner chat's replies, which have the same flaw), then set `OWNER_WA_ALERTS=true`. Until then the owner sees handoffs and deals in the dashboard and by email (ADR 0054).
