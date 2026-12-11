# 0064 — Pictures: product and business pictures, sent with the reply

Status: accepted · 2026-12-11

## Context
The founder asked for:
- up to 2 pictures per product;
- up to 3 pictures of the business, each with a description;
- one business picture marked as the welcome picture, sent with the first reply when a new chat opens;
- S3 for storage.

The founder's rules for using them:
- A picture goes **with** its text, as one WhatsApp message. A separate picture message reads differently.
- The assistant knows when a picture goes with its words, and may refer to it ("as in the photo").
- A picture is never repeated and never sent at the wrong time.

## Options
1. **Storage:**
   - S3, with presigned links that WhatsApp fetches (chosen for real use);
   - bytes in Postgres, served through a signed link from the API (chosen for local work only);
   - uploading each picture to Meta's media endpoint per number (rejected for now: it needs a re-upload per number and per 30 days).
2. **Sending:**
   - a separate image message before or after the text (rejected by the founder);
   - **one image message with the reply part as its caption (chosen).**
3. **Timing:**
   - after the reply is written, attach by keywords (rejected: the writer would not know about the picture);
   - **choose before writing, tell the writer, attach after (chosen).**

## Decision
- **Data:**
  - Pictures live in the `media_images` table (migration 0044), stored in `s3` or `db`.
  - The database enforces the limits with a trigger (2 per product, 3 per business), allows only one welcome picture, and only on a business picture. RLS applies.
  - The API checks the same limits first, so the message is clear.
- **Picture choice** (`Pipeline._choose_pictures`) happens before the writer runs, and picks ONE picture or none:
  - None in a reply that pings the business (complaint, asks for a person), answers "are you a bot?", or follows "not interested".
  - Never a picture this customer has already been sent, in any chat.
  - A product picture when the planner sets `show_picture` (asked to see it, or a product new to them). It wins over the welcome
    picture, because it answers what they asked.
  - Otherwise the welcome picture, when the chat is new: the customer has had no reply from the business for 3 days, or ever (updated by ADR 0065).
  - One per reply, so what the writer is told and what is sent can never differ.
- **The writer** receives `pictures_with_this_reply`:
  - It is told about every picture that goes with its words, the welcome picture included.
  - It may refer to a product picture briefly; its greeting can fit the welcome picture, without describing it at length.
  - With no picture, it never promises one.
- **History:** a sent picture reads `[picture: <what it shows>] caption` in the history, so the model knows the customer has seen it.
- **Attaching:**
  - A picture rides on a reply part as ONE message (`messages.kind='image'`, with the text as the caption): the welcome picture on the first part, a product picture on the part that names the product (else the last).
  - A part over 1,024 characters (WhatsApp's caption limit) carries no picture.
  - If the picture was deleted before sending, the words still go, as text.
- **Send-time checks** are unchanged (INV-7, INV-8, INV-10): an image message is a reply part like any other. Crash recovery resends it as a picture.
- **Deployment check** (`doctor`): with S3 it does a real write, read and delete. With `MEDIA_STORAGE=db` the check fails outside dev.

## Consequences
- New settings: `MEDIA_STORAGE`, `S3_*` and `MEDIA_PUBLIC_URL`, in `.env.example` and in the web and gateway examples.
- The founder supplies S3 credentials; until then, local runs use `db`.
- The simulator renders image messages; it remains a separate plugin.

## How to revisit
- If presigned S3 links prove unreliable for Meta's fetcher, upload to Meta's media endpoint and cache the media id per number.
- If customers should see more than one product picture, lift the one-per-reply rule in `_choose_pictures`.
